"""Cross-domain logging evidence and privacy contract."""
from __future__ import annotations

import logging
import sqlite3
from urllib.error import URLError

import pytest

from apps.reader.service import ReaderService
from apps.reader.storage import ReaderStorageError
from apps.wps import public_api
from docxtool.document.diagnostics.logging import OneClickFormatFormatter
from docxtool.logging_evidence import failure_description, failure_facts
from scripts.audit_logging_coverage import ROOT, audit, candidate_inventory, main, new_candidates


def test_failure_facts_follow_cause_without_private_exception_messages():
    private = FileNotFoundError("C:/SECRET/PATIENT.docx")
    outer = RuntimeError("secret document text")
    outer.__cause__ = private
    observed = failure_facts(outer)
    assert observed["exception_chain"] == "RuntimeError>FileNotFoundError"
    assert observed["error_type"] == "RuntimeError"
    assert "当前步骤" in failure_description(outer)
    assert "PATIENT" not in str(observed)
    assert "secret document text" not in str(observed)


def test_known_http_status_and_transport_are_not_mislabeled_disconnection():
    class HttpFailure(Exception):
        status = 503

    assert "HTTP 503" in failure_description(HttpFailure())
    assert "断网" not in failure_description(HttpFailure())
    assert "不能据此认定本机断网" in failure_description(ConnectionRefusedError())
    assert "超时" in failure_description(TimeoutError())
    assert "数据库" in failure_description(sqlite3.IntegrityError("sensitive SQL"))


def test_paper_human_log_retains_safe_reason_and_machine_event_only():
    record = logging.LogRecord(
        name="docx_tool.paper", level=logging.ERROR, pathname=__file__,
        lineno=30, msg="paper.template.load.failed", args=(), exc_info=None
    )
    record.paper_event = {
        "event": "paper.template.load.failed",
        "reason_summary": "当前步骤尝试访问的文件不存在；请核对输入、配置或临时文件状态",
        "stage": "template_config",
        "text_preview": "confidential content"
    }
    output = OneClickFormatFormatter().format(record)
    assert "【错误】【论文排版】" in output
    assert "当前步骤尝试访问的文件不存在" in output
    assert "[PAPER] paper.template.load.failed" in output
    assert "stage=template_config" in output
    assert "confidential content" not in output


def test_reader_sqlite_error_emits_causal_diagnostic_not_statement(monkeypatch, tmp_path, caplog):
    monkeypatch.setenv("DOCXTOOL_HOME", str(tmp_path / "home"))
    reader = ReaderService()

    def fail():
        raise sqlite3.OperationalError("private SQL / real path / book name")

    monkeypatch.setattr(reader.storage, "_connect", fail)
    with caplog.at_level(logging.DEBUG, logger="docx_tool"):
        with pytest.raises(ReaderStorageError):
            reader.storage.list_books()
    messages = [record.getMessage() for record in caplog.records]
    assert any("阅读器数据库现场诊断" in msg for msg in messages)
    assert any("阅读器数据库list_books未能完成" in msg for msg in messages)
    assert "private SQL" not in repr(messages)
    assert any(getattr(rec, "exception_chain", "") == "OperationalError" for rec in caplog.records)


def test_wps_public_transport_has_actual_evidence_without_request_details(monkeypatch, caplog):
    def failed_call(request, timeout):
        raise URLError("https://private-host/path?token=supersecret")

    monkeypatch.setattr(public_api, "urlopen", failed_call)
    api = public_api.WpsPublicApi("https://example.com")
    with caplog.at_level(logging.DEBUG, logger="docx_tool"):
        with pytest.raises(public_api.PublicApiError):
            api.client_version()
    events = [getattr(rec, "event", "") for rec in caplog.records]
    assert "wps.public_api.transport.failed.diagnostic" in events
    assert "wps.public_api.transport.failed" in events
    rendered = "\n".join(OneClickFormatFormatter().format(r) for r in caplog.records)
    assert "公网版本信息查询请求没有完成" in rendered
    assert "URLError" in rendered
    assert "supersecret" not in rendered
    assert "private-host" not in rendered
    assert "网络未连接" not in rendered


def test_logging_coverage_audit_keeps_unlogged_handlers_as_advisory(tmp_path):
    source = tmp_path / "apps" / "reader"
    source.mkdir(parents=True)
    (source / "service.py").write_text(
        "def fn():\n"
        "    try:\n"
        "        raise RuntimeError()\n"
        "    except ValueError:\n"
        "        raise\n"
        "    except RuntimeError:\n"
        "        print('handled')\n"
        "    except Exception:\n"
        "        logger.error('actual fault')\n", encoding="utf-8"
    )
    report = audit(tmp_path)
    reader = report["domains"]["reader"]
    assert reader["exception_handlers"] == 3
    assert reader["logged_locally"] == 1
    assert reader["propagated_without_local_log"] == 1
    assert reader["handled_without_local_log"] == 1
    assert len(report["unlogged_candidates"]["reader"]) == 2
    assert report["meaning"].startswith("unlogged sites require owner-by-owner")


def test_logging_coverage_audit_recognizes_owner_wrappers_and_delegation(tmp_path):
    source = tmp_path / "apps" / "wps"
    source.mkdir(parents=True)
    (source / "runtime.py").write_text(
        """def fn():
    try:
        raise RuntimeError()
    except RuntimeError as exc:
        _raise_recovery_error(exc)
    try:
        raise OSError()
    except OSError as exc:
        _log_transaction_hash_failure(exc)
        raise
    try:
        raise ValueError()
    except ValueError as exc:
        self._log_record_decode_failure(exc)
        raise
    try:
        raise OSError()
    except OSError as exc:
        handle_loop_error(exc)
""",
        encoding="utf-8",
    )

    report = audit(tmp_path)
    summary = report["domains"]["wps"]

    assert summary["exception_handlers"] == 4
    assert summary["logged_locally"] == 3
    assert summary["delegated_to_owner"] == 1
    assert report["unlogged_candidates"] == {}
    assert report["delegated_candidates"]["wps"][0]["status"] == "delegated_to_owner"


def test_logging_audit_console_uses_current_product_brand(tmp_path, capsys):
    assert main(["--root", str(tmp_path)]) == 0
    assert capsys.readouterr().out.startswith(
        "一键排版工具 logging coverage inventory"
    )


def test_logging_audit_reports_incomplete_source_scan(tmp_path, capsys):
    (tmp_path / "invalid.py").write_text("def broken(:\n", encoding="utf-8")
    (tmp_path / "invalid.js").write_bytes(b"\xff")
    report = audit(tmp_path)
    assert report["scan_errors"] == [
        {"file": "invalid.py", "error_type": "SyntaxError"},
        {"file": "invalid.js", "error_type": "UnicodeDecodeError"},
    ]
    assert main(["--root", str(tmp_path), "--json"]) == 1
    assert "scan_errors" in capsys.readouterr().out


def test_logging_audit_keeps_conditional_raise_in_owner_review(tmp_path):
    (tmp_path / "mixed.py").write_text(
        "def run(flag):\n"
        "    try:\n        work()\n"
        "    except ValueError:\n"
        "        if flag:\n            raise\n"
        "        return None\n", encoding="utf-8"
    )
    report = audit(tmp_path)
    assert report["domains"]["other"]["handled_without_local_log"] == 1


def test_logging_baseline_detects_new_sites_and_ignores_line_shifts(tmp_path):
    source = tmp_path / "example.py"
    text = "try:\n    work()\nexcept ValueError:\n    return_value = None\n"
    source.write_text(text, encoding="utf-8")
    report = audit(tmp_path)
    baseline = {"pending": candidate_inventory(report), "reviewed": []}
    source.write_text("\n\n" + text, encoding="utf-8")
    assert new_candidates(audit(tmp_path), baseline) == []
    source.write_text(text + "\n" + text, encoding="utf-8")
    assert len(new_candidates(audit(tmp_path), baseline)) == 1


def test_logging_baseline_tracks_web_and_wps_server_and_excludes_retired_copies(tmp_path):
    web = tmp_path / "frontend" / "site" / "assets"
    web.mkdir(parents=True)
    source = web / "live.js"
    source.write_text("try { run(); } catch (error) { showFailure(error); }\n", encoding="utf-8")
    (web / "official-format-settings-wps-adapter.js").write_text("try {} catch (_) {}\n", encoding="utf-8")
    server = tmp_path / "docxtool" / "wps_server"
    server.mkdir(parents=True)
    (server / "api.py").write_text("try:\n    run()\nexcept ValueError:\n    pass\n", encoding="utf-8")
    report = audit(tmp_path)
    assert report["javascript_error_sites"]["web"]["catch_blocks"] == 1
    assert report["domains"]["wps_server"]["exception_handlers"] == 1
    baseline = {"pending": candidate_inventory(report), "reviewed": []}
    source.write_text(source.read_text(encoding="utf-8") + "Promise.reject().catch(showFailure);\n", encoding="utf-8")
    assert any(row[1] == "promise_catch" for row in new_candidates(audit(tmp_path), baseline))


def test_repository_logging_candidate_baseline_has_no_unreviewed_additions():
    import json

    baseline = json.loads((ROOT / "tests" / "fixtures" / "logging_candidate_baseline.json").read_text(encoding="utf-8"))
    report = audit()
    assert not report["scan_errors"]
    assert not new_candidates(report, baseline)


def test_logging_coverage_audit_includes_source_js_catch_and_promise_sites(tmp_path):
    source = tmp_path / "apps" / "wps"
    source.mkdir(parents=True)
    (source / "runtime.mjs").write_text(
        """try { throw new Error(); } catch (error) { console.error('safe'); }
Promise.resolve().catch((error) => { console.warn('safe'); });
""",
        encoding="utf-8",
    )
    (source / "format-vue.js").write_text("console.error('bundle');\n", encoding="utf-8")
    vendor = source / "node_modules" / "vendor"
    vendor.mkdir(parents=True)
    (vendor / "vendor.js").write_text("try {} catch (error) {}\n", encoding="utf-8")

    report = audit(tmp_path)

    assert report["javascript_console_sites"]["wps"] == 2
    assert report["javascript_error_sites"]["wps"] == {
        "catch_blocks": 1,
        "promise_catch_calls": 1,
    }
    assert {row["kind"] for row in report["javascript_error_candidates"]["wps"]} == {
        "catch",
        "promise_catch",
    }
