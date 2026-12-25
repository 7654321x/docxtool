import os
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse
from unittest.mock import patch

from docxtool.application.official_document import OfficialDocumentStageError
from docxtool.web import app as server
from docxtool.web import compatibility as web_compatibility
from docxtool.web.admin_web_pages import render_admin_web_page


class ServerProductionControlsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.old_db = server._DB_PATH
        self.old_log_dir = server.LOG_DIR
        self.old_output_dir = server.OUTPUT_DIR
        self.old_upload_dir = server.UPLOAD_DIR
        self.old_admin_token = server.ADMIN_TOKEN
        self.old_proxy_secret = server.PROXY_SECRET
        self.old_frontend_origin = server.FRONTEND_ORIGIN
        self.old_admin_console_origin = server.ADMIN_CONSOLE_ORIGIN
        self.old_cookie_secure = server.COOKIE_SECURE
        self.old_admin_cookie_secure = server.ADMIN_COOKIE_SECURE
        self.old_production_mode = server.PRODUCTION_MODE
        server._DB_PATH = str(root / "stats.db")
        server.LOG_DIR = str(root / "logs")
        server.OUTPUT_DIR = str(root / "outputs")
        server.UPLOAD_DIR = str(root / "uploads")
        server.ADMIN_TOKEN = ""
        server.PROXY_SECRET = ""
        server.FRONTEND_ORIGIN = ""
        server.ADMIN_CONSOLE_ORIGIN = "https://docx.toolpp.cn"
        server.COOKIE_SECURE = False
        server.ADMIN_COOKIE_SECURE = False
        server.PRODUCTION_MODE = False
        os.makedirs(server.LOG_DIR, exist_ok=True)
        os.makedirs(server.OUTPUT_DIR, exist_ok=True)
        os.makedirs(server.UPLOAD_DIR, exist_ok=True)
        server._sql_init()
        with server.TASKS_LOCK:
            server.TASKS.clear()
        with server.QUEUE_COND:
            server.TASK_QUEUE.clear()

    def tearDown(self):
        server._DB_PATH = self.old_db
        server.LOG_DIR = self.old_log_dir
        server.OUTPUT_DIR = self.old_output_dir
        server.UPLOAD_DIR = self.old_upload_dir
        server.ADMIN_TOKEN = self.old_admin_token
        server.PROXY_SECRET = self.old_proxy_secret
        server.FRONTEND_ORIGIN = self.old_frontend_origin
        server.ADMIN_CONSOLE_ORIGIN = self.old_admin_console_origin
        server.COOKIE_SECURE = self.old_cookie_secure
        server.ADMIN_COOKIE_SECURE = self.old_admin_cookie_secure
        server.PRODUCTION_MODE = self.old_production_mode
        with server.TASKS_LOCK:
            server.TASKS.clear()
        with server.QUEUE_COND:
            server.TASK_QUEUE.clear()
        self.tmp.cleanup()

    def test_user_files_and_task_records_have_permanent_retention(self):
        self.assertEqual(server.FILE_RETENTION_POLICY, "permanent")
        self.assertIsNone(server.FILE_TTL)
        self.assertIsNone(server.TASK_RETENTION_HOURS)

    def test_default_tokens_allow_simple_startup(self):
        self.assertEqual(server.DEFAULT_ADMIN_TOKEN, "7654321xxx")
        self.assertGreaterEqual(len(server.DEFAULT_PROXY_SECRET), 48)
        self.assertNotIn(" ", server.DEFAULT_PROXY_SECRET)

    def test_startup_urls_use_clean_monitor_url(self):
        urls = server._startup_urls()

        self.assertEqual(urls["tool"], "http://127.0.0.1:9527")
        self.assertEqual(urls["admin_login"], "http://127.0.0.1:9527/admin/login")
        self.assertEqual(urls["monitor"], "http://127.0.0.1:9527/monitor")
        self.assertEqual(urls["health"], "http://127.0.0.1:9527/health")
        self.assertEqual(urls["ready"], "http://127.0.0.1:9527/ready")

    def test_public_startup_urls_show_pages_as_the_only_browser_entry(self):
        server.FRONTEND_ORIGIN = "https://docx.toolpp.cn"
        server.ADMIN_CONSOLE_ORIGIN = "https://unexpected.example"

        self.assertEqual(
            server._public_startup_urls(),
            {
                "frontend": "https://docx.toolpp.cn",
                "admin_login": "https://docx.toolpp.cn/admin/login",
            },
        )

    def test_backend_binds_to_loopback_by_default(self):
        self.assertEqual(server.BIND_HOST, "127.0.0.1")
        self.assertEqual(server._server_bind_address(), ("127.0.0.1", server.PORT))

    def test_parse_frontend_origin_normalizes_safe_values(self):
        self.assertEqual(server.parse_frontend_origin(""), "")
        self.assertEqual(
            server.parse_frontend_origin("  https://example.pages.dev/  "),
            "https://example.pages.dev",
        )
        self.assertEqual(
            server.parse_frontend_origin("http://localhost:3000/"),
            "http://localhost:3000",
        )

    def test_parse_frontend_origin_rejects_unsafe_values(self):
        invalid_values = [
            "ftp://example.com",
            "https://user:pass@example.com",
            "https://example.com/app",
            "https://example.com?x=1",
            "https://example.com#frag",
            "https:///missing-host",
        ]

        for value in invalid_values:
            with self.subTest(value=value), self.assertRaises(ValueError):
                server.parse_frontend_origin(value)

    def test_parse_frontend_origin_requires_https_for_public_production_origin(self):
        with self.assertRaisesRegex(ValueError, "https"):
            server.parse_frontend_origin("http://example.com", production_mode=True)

        self.assertEqual(
            server.parse_frontend_origin("http://localhost:3000", production_mode=True),
            "http://localhost:3000",
        )

    def test_resolve_cookie_secure_defaults_and_explicit_values(self):
        self.assertTrue(server.resolve_cookie_secure("https://example.pages.dev"))
        self.assertFalse(server.resolve_cookie_secure("http://localhost:3000"))
        self.assertTrue(server.resolve_cookie_secure("http://localhost:3000", "true"))
        self.assertFalse(server.resolve_cookie_secure("https://example.pages.dev", "false"))

    def test_resolve_cookie_secure_rejects_https_frontend_when_false_in_production(self):
        with self.assertRaisesRegex(ValueError, "COOKIE_SECURE=false"):
            server.resolve_cookie_secure("https://example.pages.dev", "false", production_mode=True)

    def test_admin_session_cookie_uses_secure_when_configured(self):
        server.ADMIN_COOKIE_SECURE = True
        secure_cookie = server._admin_cookie_header("session-id")

        self.assertIn("HttpOnly", secure_cookie)
        self.assertIn("SameSite=Strict", secure_cookie)
        self.assertIn("Path=/", secure_cookie)
        self.assertIn("Secure", secure_cookie)

        server.ADMIN_COOKIE_SECURE = False
        local_cookie = server._admin_cookie_header("session-id")

        self.assertIn("HttpOnly", local_cookie)
        self.assertNotIn("Secure", local_cookie)

    def test_cors_headers_match_configured_origin_exactly(self):
        headers = server.cors_headers_for_request(
            "https://example.pages.dev",
            frontend_origin="https://example.pages.dev",
        )

        self.assertEqual(headers["Access-Control-Allow-Origin"], "https://example.pages.dev")
        self.assertEqual(headers["Access-Control-Allow-Credentials"], "true")
        self.assertIn("POST", headers["Access-Control-Allow-Methods"])
        self.assertIn("X-CSRF-Token", headers["Access-Control-Allow-Headers"])
        self.assertNotIn("X-Admin-Token", headers["Access-Control-Allow-Headers"])

        self.assertEqual(
            server.cors_headers_for_request(
                "https://evil.example",
                frontend_origin="https://example.pages.dev",
            ),
            {},
        )

    def test_cors_headers_without_config_only_allow_local_development_origins(self):
        self.assertEqual(
            server.cors_headers_for_request("https://example.pages.dev", frontend_origin=""),
            {},
        )

        headers = server.cors_headers_for_request("http://localhost:3000", frontend_origin="")
        self.assertEqual(headers["Access-Control-Allow-Origin"], "http://localhost:3000")

    def test_queue_position_reports_people_ahead(self):
        server._enqueue_task("task-a", "a.docx", "a.docx", "203.0.113.1", "ua")
        server._enqueue_task("task-b", "b.docx", "b.docx", "203.0.113.1", "ua")
        server._enqueue_task("task-c", "c.docx", "c.docx", "203.0.113.1", "ua")

        self.assertEqual(server._task_queue_info("task-a"), {
            "queue_position": 1,
            "queue_ahead": 0,
            "message": "排队中，前方还有 0 个任务",
        })
        self.assertEqual(server._task_queue_info("task-c"), {
            "queue_position": 3,
            "queue_ahead": 2,
            "message": "排队中，前方还有 2 个任务",
        })

    def test_accepted_upload_paths_live_under_project_upload_dir(self):
        task_upload = server._task_upload_input_path("task-a", "测试 文件.docx")
        self.assertTrue(task_upload.startswith(server.UPLOAD_DIR))
        self.assertTrue(task_upload.endswith(os.path.join("task-a", "input.docx")))

    def test_enqueue_task_is_visible_in_monitor_immediately(self):
        queued_path = Path(server.OUTPUT_DIR) / "queued-input.docx"
        queued_path.write_bytes(b"PK queued")

        server._enqueue_task("task-a", str(queued_path), "queued.docx", "203.0.113.7", "ua")

        stats = server.get_sql_stats()
        self.assertEqual(stats["total"], 1)
        self.assertEqual(stats["recent"][0]["status"], "queued")
        self.assertEqual(stats["recent"][0]["filename"], "queued.docx")
        self.assertEqual(stats["top_ips"][0]["ip"], "203.0.113.7")

    def test_ip_geolocation_is_scheduled_for_new_and_historical_tasks(self):
        queued_path = Path(server.OUTPUT_DIR) / "queued-input.docx"
        queued_path.write_bytes(b"PK queued")
        scheduled = []

        with patch.object(
            web_compatibility,
            "_schedule_ip_geolocation",
            side_effect=lambda ip: scheduled.append(ip) or True,
        ):
            server._enqueue_task(
                "task-geo",
                str(queued_path),
                "queued.docx",
                "8.8.8.8",
                "ua",
            )
            self.assertEqual(scheduled, ["8.8.8.8"])

            server.get_sql_stats()
            self.assertEqual(scheduled, ["8.8.8.8", "8.8.8.8"])

            detail = server.get_admin_task_detail("task-geo")
            self.assertEqual(detail["client_ip"], "8.8.8.8")
            self.assertEqual(scheduled, ["8.8.8.8", "8.8.8.8", "8.8.8.8"])

    def test_enqueue_task_full_does_not_leave_persisted_row(self):
        queued_path = Path(server.OUTPUT_DIR) / "queued-input.docx"
        queued_path.write_bytes(b"PK queued")
        old_max_queue = server.MAX_QUEUE
        server.MAX_QUEUE = 0
        try:
            with self.assertRaises(OverflowError):
                server._enqueue_task("task-a", str(queued_path), "queued.docx", "203.0.113.7", "ua")
        finally:
            server.MAX_QUEUE = old_max_queue

        with server._SQL_LOCK:
            conn = server._sql()
            row = conn.execute("SELECT 1 FROM tasks WHERE id=?", ("task-a",)).fetchone()
            conn.close()
        self.assertIsNone(row)
        self.assertNotIn("task-a", server.TASK_QUEUE)

    def test_completed_task_updates_queued_monitor_record(self):
        queued_path = Path(server.OUTPUT_DIR) / "queued-input.docx"
        queued_path.write_bytes(b"PK queued")
        server._enqueue_task("task-a", str(queued_path), "queued.docx", "203.0.113.7", "ua")

        server.log_sql(
            "task-a", "203.0.113.7", "ua", "queued.docx", 9,
            "NORMAL", 5, 1, 4, 1200, "done",
            log_filename="task-a.log", log_path=str(Path(server.LOG_DIR) / "task-a.log"),
        )

        stats = server.get_sql_stats()
        self.assertEqual(stats["total"], 1)
        self.assertEqual(stats["done"], 1)
        self.assertEqual(stats["recent"][0]["status"], "done")
        self.assertEqual(stats["recent"][0]["log_filename"], "task-a.log")

    def test_task_times_use_python_local_24_hour_clock(self):
        with patch.object(server, "_now_local", return_value="2026-06-02 13:24:00", create=True):
            server.log_sql(
                "task-a", "203.0.113.7", "ua", "done.docx", 9,
                "NORMAL", 5, 1, 4, 1200, "done",
            )

        with server._SQL_LOCK:
            conn = server._sql()
            row = conn.execute("SELECT created_at, done_at FROM tasks WHERE id=?", ("task-a",)).fetchone()
            conn.close()

        self.assertEqual(row["created_at"], "2026-06-02 13:24:00")
        self.assertEqual(row["done_at"], "2026-06-02 13:24:00")

    def test_now_local_uses_system_local_24_hour_clock(self):
        local_time = time.struct_time((2026, 6, 2, 13, 24, 0, 1, 153, -1))
        with patch.object(server.time, "localtime", return_value=local_time):
            self.assertEqual(server._now_local(), "2026-06-02 13:24:00")

    def test_queued_task_time_uses_python_local_24_hour_clock(self):
        with patch.object(server, "_now_local", return_value="2026-06-02 13:24:00", create=True):
            server.record_task_queued("task-a", "203.0.113.7", "ua", "queued.docx", 9)

        with server._SQL_LOCK:
            conn = server._sql()
            row = conn.execute("SELECT created_at, done_at FROM tasks WHERE id=?", ("task-a",)).fetchone()
            conn.close()

        self.assertEqual(row["created_at"], "2026-06-02 13:24:00")
        self.assertEqual(row["done_at"], "")

    def test_task_is_not_marked_done_before_stats_are_written(self):
        input_path = Path(server.OUTPUT_DIR) / "input.docx"
        input_path.write_bytes(b"PK input")
        observed_statuses = []

        class FakeParagraph:
            type_id = "body"

        class FakeDocData:
            doc_mode = "NORMAL"
            paragraphs = [FakeParagraph()]

        recognition = SimpleNamespace(
            document=FakeDocData(),
            rules=(),
            settings=SimpleNamespace(),
            features={},
        )

        def fake_recognize(*_args, **_kwargs):
            return recognition

        def fake_format(_recognition, output_path, **_kwargs):
            Path(output_path).write_bytes(b"PK output")

        def fake_log_sql(*_args, **_kwargs):
            with server.TASKS_LOCK:
                observed_statuses.append(server.TASKS["task-a"].get("status"))

        with server.TASKS_LOCK:
            server.TASKS["task-a"] = {"status": "processing"}

        with patch.object(server, "recognize_official_document", fake_recognize), \
             patch.object(server, "format_recognized_official_document", fake_format), \
             patch.object(server, "log_sql", fake_log_sql), \
             patch.object(server, "DocxImporter", create=True, side_effect=AssertionError("legacy importer called")), \
             patch.object(server, "export_doc", create=True, side_effect=AssertionError("legacy exporter called")):
            server._process_task("task-a", str(input_path), "input.docx", "203.0.113.7", "ua")

        self.assertEqual(observed_statuses, ["processing"])
        self.assertEqual(server._public_task_state("task-a")["status"], "done")
        self.assertTrue(input_path.exists())

    def test_invalid_generated_docx_is_not_marked_done_or_downloadable(self):
        input_path = Path(server.OUTPUT_DIR) / "input.docx"
        input_path.write_bytes(b"PK input")

        class FakeParagraph:
            type_id = "body"

        class FakeDocData:
            doc_mode = "NORMAL"
            paragraphs = [FakeParagraph()]

        recognition = SimpleNamespace(
            document=FakeDocData(),
            rules=(),
            settings=SimpleNamespace(),
            features={},
        )

        def fake_recognize(*_args, **_kwargs):
            return recognition

        def fake_format(_recognition, output_path, **_kwargs):
            with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr(
                    "[Content_Types].xml",
                    "<?xml version='1.0' encoding='UTF-8'?>"
                    "<Types xmlns='http://schemas.openxmlformats.org/package/2006/content-types'>"
                    "<Default Extension='rels' ContentType='application/vnd.openxmlformats-package.relationships+xml'/>"
                    "<Default Extension='xml' ContentType='application/xml'/>"
                    "<Default Extension='png' ContentType='image/png'/>"
                    "<Override PartName='/word/document.xml' "
                    "ContentType='application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml'/>"
                    "</Types>",
                )
                zf.writestr(
                    "_rels/.rels",
                    "<?xml version='1.0' encoding='UTF-8'?>"
                    "<Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'>"
                    "<Relationship Id='rId1' "
                    "Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument' "
                    "Target='word/document.xml'/>"
                    "</Relationships>",
                )
                zf.writestr(
                    "word/document.xml",
                    "<?xml version='1.0' encoding='UTF-8'?>"
                    "<w:document xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/2006/main' "
                    "xmlns:r='http://schemas.openxmlformats.org/officeDocument/2006/relationships'>"
                    "<w:body><w:p><w:r><w:drawing r:embed='rIdBroken'/></w:r></w:p><w:sectPr/></w:body>"
                    "</w:document>",
                )
                zf.writestr(
                    "word/_rels/document.xml.rels",
                    "<?xml version='1.0' encoding='UTF-8'?>"
                    "<Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'>"
                    "<Relationship Id='rIdBroken' "
                    "Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/image' "
                    "Target='media/missing.png'/>"
                    "</Relationships>",
                )

            cause = RuntimeError("MISSING_REL_TARGET: missing media/missing.png")
            cause.code = "MISSING_REL_TARGET"
            cause.message = "missing media/missing.png"
            raise OfficialDocumentStageError("integrity_validation") from cause

        with server.TASKS_LOCK:
            server.TASKS["task-invalid"] = {"status": "processing"}

        with patch.object(server, "recognize_official_document", fake_recognize), \
             patch.object(server, "format_recognized_official_document", fake_format), \
             patch.object(server, "DocxImporter", create=True, side_effect=AssertionError("legacy importer called")), \
             patch.object(server, "export_doc", create=True, side_effect=AssertionError("legacy exporter called")):
            server._process_task("task-invalid", str(input_path), "input.docx", "203.0.113.7", "ua")

        state = server._public_task_state("task-invalid")
        self.assertEqual(state["status"], "error")
        self.assertEqual(state["error_code"], "OUTPUT_DOCX_INVALID")
        self.assertEqual(state["message"], "排版失败")
        self.assertNotIn("error", state)
        self.assertNotIn("error_message", state)
        self.assertTrue(input_path.exists())
        self.assertFalse((Path(server.OUTPUT_DIR) / "task-invalid").exists())

        with server._SQL_LOCK:
            conn = server._sql()
            row = conn.execute(
                "SELECT status, error_code, error_message, output_path FROM tasks WHERE id=?",
                ("task-invalid",),
            ).fetchone()
            conn.close()
        self.assertEqual(row["status"], "error")
        self.assertEqual(row["error_code"], "OUTPUT_DOCX_INVALID")
        self.assertIn("MISSING_REL_TARGET", row["error_message"])
        self.assertEqual(row["output_path"], "")

    def test_processed_input_is_retained_even_when_formatting_fails(self):
        result = {
            "status": "error",
            "error_code": "TASK_PROCESSING_ERROR",
            "error_message": "internal",
        }
        task_id = "failed-retention"
        task_dir = Path(server.UPLOAD_DIR) / task_id
        task_dir.mkdir(parents=True, exist_ok=True)
        input_path = task_dir / "input.docx"
        input_path.write_bytes(b"input")
        with patch.object(server, "_task_process_direct", return_value=dict(result)), \
             patch.object(server, "_record_task_result"):
            server._process_task(task_id, str(input_path), "input.docx")
        self.assertTrue(input_path.exists())
        server._cleanup_incomplete_upload(task_id, str(input_path))

    def test_processing_task_has_no_queue_ahead(self):
        with server.TASKS_LOCK:
            server.TASKS["task-a"] = {"status": "processing"}

        self.assertEqual(server._public_task_state("task-a")["queue_ahead"], 0)
        self.assertEqual(server._public_task_state("task-a")["message"], "正在排版")

    def test_startup_recovery_marks_inflight_tasks_interrupted(self):
        with server._SQL_LOCK:
            conn = server._sql()
            conn.execute(
                "INSERT INTO tasks (id, ip, ua, filename, status, created_at, done_at) VALUES (?,?,?,?,?,?,?)",
                ("task-a", "203.0.113.7", "ua", "queued.docx", "processing", "2026-06-02 13:24:00", ""),
            )
            conn.commit()
            conn.close()

        recovered = server._recover_inflight_tasks_on_startup()
        self.assertEqual(recovered, 1)
        with server._SQL_LOCK:
            conn = server._sql()
            row = conn.execute("SELECT status, error, done_at FROM tasks WHERE id=?", ("task-a",)).fetchone()
            conn.close()
        self.assertEqual(row["status"], "interrupted")
        self.assertEqual(row["error"], "服务重启后任务中断")
        self.assertNotEqual(row["done_at"], "")

    def test_admin_token_accepts_query_header_or_cookie(self):
        self.assertFalse(server._admin_authorized(urlparse("/monitor"), {}, ""))

        server.ADMIN_TOKEN = "secret"

        self.assertFalse(server._admin_authorized(urlparse("/monitor"), {}, ""))
        self.assertTrue(server._admin_authorized(urlparse("/monitor?token=secret"), {}, ""))
        self.assertTrue(server._admin_authorized(urlparse("/monitor"), {"X-Admin-Token": "secret"}, ""))
        self.assertTrue(server._admin_authorized(urlparse("/monitor"), {}, "admin_token=secret"))

    def test_admin_session_cookie_round_trip(self):
        session = server._create_admin_session("ua", "203.0.113.7")
        cookie = server._admin_cookie_header(session["session_id"])
        headers = {"Cookie": cookie}

        from_headers = server._admin_session_from_headers(headers)
        self.assertEqual(from_headers["session_id"], session["session_id"])
        self.assertEqual(from_headers["csrf_token"], session["csrf_token"])
        self.assertIn(server.ADMIN_SESSION_COOKIE, cookie)

    def test_file_api_rejects_direct_requests_when_proxy_secret_is_unset(self):
        server.PROXY_SECRET = ""

        self.assertFalse(server._file_api_authorized({}))

    def test_file_api_requires_proxy_secret_when_configured(self):
        server.PROXY_SECRET = "proxy-secret"

        self.assertFalse(server._file_api_authorized({}))
        self.assertFalse(server._file_api_authorized({"X-Proxy-Secret": "wrong"}))
        self.assertTrue(server._file_api_authorized({"X-Proxy-Secret": "proxy-secret"}))

    def test_file_api_uses_real_loopback_peer_not_host_header(self):
        server.PROXY_SECRET = "proxy-secret"

        self.assertFalse(server._file_api_authorized({"Host": "127.0.0.1:9527"}, ("203.0.113.8", 1234)))
        self.assertFalse(server._file_api_authorized({"Host": "localhost:9527"}, ("203.0.113.8", 1234)))
        self.assertTrue(server._file_api_authorized({}, ("127.0.0.1", 1234)))
        self.assertTrue(server._file_api_authorized({}, ("::1", 1234)))

    def test_cleanup_expired_outputs_keeps_all_files(self):
        old_file = Path(server.OUTPUT_DIR) / "old.docx"
        new_file = Path(server.OUTPUT_DIR) / "new.docx"
        old_file.write_text("old", encoding="utf-8")
        new_file.write_text("new", encoding="utf-8")
        old_mtime = time.time() - 10 * 365 * 24 * 60 * 60
        os.utime(old_file, (old_mtime, old_mtime))

        result = server._cleanup_expired_outputs()

        self.assertEqual(result["removed"], 0)
        self.assertTrue(old_file.exists())
        self.assertTrue(new_file.exists())

    def test_cleanup_expired_inputs_keeps_all_files(self):
        old_runtime_tmp = server.RUNTIME_TMP_DIR
        with tempfile.TemporaryDirectory() as tmp:
            server.RUNTIME_TMP_DIR = str(Path(tmp) / "tmp")
            task_dir = Path(server.RUNTIME_TMP_DIR) / "task-input"
            task_dir.mkdir(parents=True)
            old_file = task_dir / "input.docx"
            new_file = task_dir / "new-input.docx"
            old_file.write_text("old", encoding="utf-8")
            new_file.write_text("new", encoding="utf-8")
            old_mtime = time.time() - 10 * 365 * 24 * 60 * 60
            os.utime(old_file, (old_mtime, old_mtime))

            result = server._cleanup_expired_tmp()

            self.assertEqual(result["removed"], 0)
            self.assertTrue(old_file.exists())
            self.assertTrue(new_file.exists())
        server.RUNTIME_TMP_DIR = old_runtime_tmp

    def test_health_ready_version_payloads(self):
        self.assertEqual(server._health_payload()["status"], "ok")

        with patch(
            "docxtool.web.app._task_worker_readiness",
            return_value={"ok": True, "alive_count": 2, "expected_count": 2},
        ):
            ready = server._ready_payload()
        self.assertTrue(ready["ok"], ready)
        self.assertTrue(ready["checks"]["database"])
        self.assertTrue(ready["checks"]["output_dir"])
        self.assertTrue(ready["checks"]["log_dir"])
        self.assertTrue(ready["checks"]["workers"])

        version = server._version_payload()
        self.assertEqual(version["file_retention_policy"], "permanent")
        self.assertIsNone(version["file_ttl_seconds"])
        self.assertEqual(version["max_upload_mb"], 10)
        self.assertIn("started_at", version)

        server.PROXY_SECRET = "proxy-secret"
        self.assertTrue(server._version_payload()["proxy_secret_required"])
        server.PROXY_SECRET = ""
        self.assertTrue(server._version_payload()["proxy_secret_required"])
        self.assertFalse(server._version_payload()["proxy_secret_configured"])

    def test_production_file_api_requires_proxy_secret_even_from_loopback(self):
        old_production = server.PRODUCTION_MODE
        old_proxy_secret = server.PROXY_SECRET
        try:
            server.PRODUCTION_MODE = True
            server.PROXY_SECRET = "proxy-secret"
            self.assertFalse(server._file_api_authorized({}, ("127.0.0.1", 9527)))
            self.assertTrue(
                server._file_api_authorized(
                    {"X-Proxy-Secret": server.PROXY_SECRET},
                    ("127.0.0.1", 9527),
                )
            )
        finally:
            server.PRODUCTION_MODE = old_production
            server.PROXY_SECRET = old_proxy_secret

    def test_error_payload_has_stable_code(self):
        self.assertEqual(
            server._error_payload("FILE_TOO_LARGE", "文件过大")["code"],
            "FILE_TOO_LARGE",
        )

    def test_admin_pages_use_session_forms_not_query_tokens(self):
        server.log_sql(
            "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
            "203.0.113.8", "ua", "a.docx", 100, "NORMAL",
            3, 1, 2, 1200, "done",
        )
        session = server._create_admin_session("ua", "203.0.113.8")
        stats = server.get_sql_stats()
        runtime = server._version_payload()
        self.assertEqual(runtime["file_retention_policy"], "permanent")
        for section in ("tasks", "security", "runtime"):
            with self.subTest(section=section):
                html = render_admin_web_page(
                    section=section, stats=stats, query=stats["query"],
                    readiness={"ok": True}, runtime=runtime,
                    limit=server._limit_settings(),
                    csrf_input=server._csrf_hidden_input(session["csrf_token"]),
                )
                self.assertNotIn('action="/cleanup"', html)
                self.assertIn('name="csrf_token" value="' + session["csrf_token"], html)
                self.assertNotIn('token=', html)

    def test_monitor_query_keeps_pagination_and_ignores_time_filters(self):
        query = server._monitor_query_from(
            urlparse("/monitor?start=2026-06-01T09:30&end=2026-06-02&recent_page=2&ip_page=3&recent_size=50&ip_size=999")
        )

        self.assertNotIn("start", query)
        self.assertNotIn("end", query)
        self.assertEqual(query["recent_page"], 2)
        self.assertEqual(query["ip_page"], 3)
        self.assertEqual(query["recent_size"], 50)
        self.assertEqual(query["ip_size"], 100)

    def test_monitor_query_defaults_to_fifty_rows_per_page(self):
        query = server._monitor_query_from(urlparse("/monitor"))

        self.assertEqual(query["recent_size"], 50)
        self.assertEqual(query["ip_size"], 50)

    def test_sql_stats_support_pagination_without_time_filtering(self):
        for i in range(25):
            server.log_sql(
                f"task-{i}", f"203.0.113.{i % 3}", "ua", f"file-{i}.docx",
                100 + i, "NORMAL", 3, 1, 2, 1000, "done",
            )
            created = f"2026-06-01 10:{i:02d}:00" if i < 22 else "2026-05-01 10:00:00"
            with server._SQL_LOCK:
                conn = server._sql()
                conn.execute("UPDATE tasks SET created_at=? WHERE id=?", (created, f"task-{i}"))
                conn.commit()
                conn.close()

        stats = server.get_sql_stats({
            "start": "2026-06-01 00:00:00",
            "end": "2026-06-01 23:59:59",
            "recent_page": 2,
            "recent_size": 10,
            "ip_page": 1,
            "ip_size": 2,
        })

        self.assertEqual(stats["total"], 25)
        self.assertEqual(stats["recent_total"], 25)
        self.assertEqual(stats["recent_page"], 2)
        self.assertEqual(stats["recent_pages"], 3)
        self.assertEqual(len(stats["recent"]), 10)
        self.assertEqual(stats["recent"][0]["filename"], "file-11.docx")
        self.assertEqual(stats["ip_total"], 3)
        self.assertEqual(stats["ip_pages"], 2)
        self.assertEqual(len(stats["top_ips"]), 2)

    def test_sql_stats_clamps_out_of_range_pages_to_visible_data(self):
        for i in range(3):
            server.log_sql(
                f"task-{i}", f"203.0.113.{i}", "ua", f"file-{i}.docx",
                100, "NORMAL", 3, 1, 2, 1000, "done",
            )

        stats = server.get_sql_stats({
            "recent_page": 99,
            "recent_size": 20,
            "ip_page": 99,
            "ip_size": 20,
        })

        self.assertEqual(stats["total"], 3)
        self.assertEqual(stats["recent_page"], 1)
        self.assertEqual(stats["recent_pages"], 1)
        self.assertEqual(len(stats["recent"]), 3)
        self.assertEqual(stats["ip_page"], 1)
        self.assertEqual(stats["ip_pages"], 1)
        self.assertEqual(len(stats["top_ips"]), 3)

    def test_recent_tasks_sort_by_created_at_when_insert_order_differs(self):
        server.log_sql(
            "old-task", "203.0.113.1", "ua", "old.docx",
            100, "NORMAL", 3, 1, 2, 1000, "done",
        )
        server.log_sql(
            "new-task", "203.0.113.2", "ua", "new.docx",
            100, "NORMAL", 3, 1, 2, 1000, "done",
        )
        with server._SQL_LOCK:
            conn = server._sql()
            conn.execute("UPDATE tasks SET created_at=? WHERE id=?", ("2026-01-01 00:00:00", "new-task"))
            conn.commit()
            conn.close()

        stats = server.get_sql_stats()

        self.assertEqual(stats["recent"][0]["filename"], "old.docx")

    def test_active_ips_use_latest_insert_order_when_activity_times_tie(self):
        server.log_sql(
            "old-task-1", "203.0.113.10", "ua", "old-1.docx",
            100, "NORMAL", 3, 1, 2, 1000, "done",
        )
        server.log_sql(
            "old-task-2", "203.0.113.10", "ua", "old-2.docx",
            100, "NORMAL", 3, 1, 2, 1000, "done",
        )
        server.log_sql(
            "new-task", "203.0.113.99", "ua", "new.docx",
            100, "NORMAL", 3, 1, 2, 1000, "done",
        )
        with server._SQL_LOCK:
            conn = server._sql()
            conn.execute(
                "UPDATE tasks SET created_at=? WHERE id IN (?,?,?)",
                ("2026-01-01 12:00:00", "old-task-1", "old-task-2", "new-task"),
            )
            conn.commit()
            conn.close()

        stats = server.get_sql_stats()

        self.assertEqual(stats["top_ips"][0]["ip"], "203.0.113.99")
        self.assertEqual(stats["top_ips"][0]["last_filename"], "new.docx")

    def test_current_task_center_uses_canonical_filters_and_links(self):
        stats = server.get_sql_stats({"recent_page": 2, "recent_size": 20})
        html = render_admin_web_page(
            section="tasks", stats=stats, query=stats["query"],
            readiness={"ok": True}, runtime={}, limit={}, csrf_input="",
        )
        self.assertIn('href="/admin/web/tasks', html)
        self.assertIn('name="page_size"', html)
        self.assertIn('name="date_range"', html)
        self.assertNotIn('name="recent_size"', html)
        self.assertNotIn('href="/monitor?', html)
        self.assertNotIn('http-equiv="refresh"', html)
        self.assertNotIn('token=', html)

    def test_admin_log_redacts_sensitive_headers(self):
        source = "\n".join([
            "PROXY_SECRET=server-secret",
            "Authorization: Bearer private-token",
            "Cookie: docxtool_admin_session=session-id",
            "normal diagnostic line",
        ])

        redacted = server._redact_sensitive_log(source)

        self.assertNotIn("server-secret", redacted)
        self.assertNotIn("private-token", redacted)
        self.assertNotIn("session-id", redacted)
        self.assertEqual(redacted.count("[REDACTED]"), 3)
        self.assertIn("normal diagnostic line", redacted)


if __name__ == "__main__":
    unittest.main()
