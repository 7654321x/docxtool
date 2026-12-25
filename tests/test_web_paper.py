"""Focused Web contract tests for the unified paper formatting mode."""

from __future__ import annotations

import logging
import base64
import json
from pathlib import Path
from zipfile import ZipFile

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from apps.paper import PaperError, PaperService
from apps.paper.format_settings import resolve_paper_profile
from apps.paper.profile_store import PaperProfileError, PaperProfileStore
from apps.paper.templates import template_mapping
from docxtool.web.file_utils import safe_download_filename, safe_file_identifier
from docxtool.web.format_request import (
    FormatConfigRequestError,
    decode_paper_format_config,
    upload_request_meta,
    validate_requested_processing_mode,
)
from docxtool.web.handler_dispatch import dispatch_get
from docxtool.web.paper_adapter import PaperWebError, config_from_web_overlay, list_web_templates, process_paper_task, validate_template_id
from docxtool.web.paper_route_handlers import handle_paper_templates
from docxtool.web.task_paths import ensure_path_within


def _make_paper(path: Path) -> None:
    """Create a small valid DOCX fixture that exercises the paper service."""
    document = Document()
    for text in (
        "某某大学本科毕业论文",
        "摘 要",
        "本文研究一个示例问题。",
        "关键词：示例；排版",
        "第一章 绪论",
        "这是正文。",
        "一、研究背景",
        "这是第二段正文。",
        "参考文献",
        "[1] 示例文献。",
    ):
        document.add_paragraph(text)
    document.save(path)


def _paper_adapter_kwargs(tmp_path: Path) -> dict:
    output_root = tmp_path / "outputs"
    log_dir = tmp_path / "logs"

    def make_document_log_path(_kind: str, *, log_dir: str, suffix: str) -> str:
        return str(Path(log_dir) / f"paper-{suffix}.log")

    return {
        "log_dir": str(log_dir),
        "output_root_dir": str(output_root),
        "make_document_log_path": make_document_log_path,
        "set_context_log_path": lambda _path: object(),
        "reset_context_log_path": lambda _token: None,
        "task_output_dir": lambda task_id: str(output_root / task_id),
        "task_output_path": lambda task_id: str(output_root / task_id / "result.docx"),
        "ensure_path_within": ensure_path_within,
        "safe_file_identifier": safe_file_identifier,
        "safe_download_filename": safe_download_filename,
        "logger": logging.getLogger("docxtool.test.web.paper"),
        "now": iter((100.0, 102.5)).__next__,
    }


def test_paper_template_catalog_exposes_canonical_details_and_is_path_free() -> None:
    payload = list_web_templates()

    assert set(payload) == {"default_template_id", "templates"}
    assert payload["default_template_id"] == "xizheng"
    assert payload["templates"]
    assert payload["templates"][0]["id"] == "xizheng"
    assert payload["templates"][0]["name"] == "文科类通用格式"
    for template in payload["templates"]:
        assert set(template) == {"id", "name", "description", "details"}
        assert template["id"]
        assert template["name"]
        assert template["details"]["template_id"] == template["id"]
        assert template["details"]["global_settings"]["page_size"] == "A4"
        assert template["details"]["style_rules"]["正文_段落"]["properties"]["font"] == "宋体"
        assert "resources" not in template["description"]
        assert "\\" not in template["description"]


def test_paper_request_requires_template_and_rejects_official_options() -> None:
    missing = upload_request_meta({"X-Format-Mode": "paper"})
    with pytest.raises(FormatConfigRequestError) as missing_error:
        validate_requested_processing_mode(
            None,
            missing,
            paper_template_validator=validate_template_id,
        )
    assert missing_error.value.code == "PAPER_TEMPLATE_REQUIRED"

    paper_with_config = upload_request_meta(
        {
            "X-Format-Mode": "paper",
            "X-Paper-Template-Id": "xizheng",
            "X-Format-Config": "encoded",
        }
    )
    with pytest.raises(FormatConfigRequestError) as config_error:
        validate_requested_processing_mode(None, paper_with_config)
    assert config_error.value.code == "PAPER_FORMAT_CONFIG_FORBIDDEN"

    paper_with_preset = upload_request_meta(
        {
            "X-Format-Mode": "paper",
            "X-Paper-Template-Id": "xizheng",
            "X-Preset-Id": "official_document",
        }
    )
    with pytest.raises(FormatConfigRequestError) as preset_error:
        validate_requested_processing_mode(None, paper_with_preset)
    assert preset_error.value.code == "PAPER_OFFICIAL_OPTIONS_FORBIDDEN"


def test_official_request_rejects_paper_template_and_valid_paper_request_isolated() -> None:
    official_with_paper = upload_request_meta(
        {
            "X-Format-Mode": "official",
            "X-Paper-Template-Id": "xizheng",
        }
    )
    with pytest.raises(FormatConfigRequestError) as error:
        validate_requested_processing_mode(None, official_with_paper)
    assert error.value.code == "PAPER_OPTIONS_FORBIDDEN"

    paper = upload_request_meta(
        {
            "X-Format-Mode": "paper",
            "X-Paper-Template-Id": "science_general",
        }
    )
    validate_requested_processing_mode(None, paper, paper_template_validator=validate_template_id)
    assert paper["format_mode"] == "paper"
    assert paper["paper_template_id"] == "science_general"
    assert paper["processing_strategy"] == ""


def test_sparse_paper_overlay_is_decoded_and_bound_to_selected_template() -> None:
    overlay = {"template_id": "xizheng", "global_settings": {"margin_top": "3cm"}}
    encoded = base64.urlsafe_b64encode(json.dumps(overlay).encode()).decode().rstrip("=")
    decoded = decode_paper_format_config(
        encoded,
        "base64url-json",
        max_header_bytes=64 * 1024,
        max_json_bytes=48 * 1024,
    )
    request = upload_request_meta({"X-Format-Mode": "paper", "X-Paper-Template-Id": "xizheng"})
    request["paper_format_config"] = decoded
    validate_requested_processing_mode(None, request, paper_template_validator=validate_template_id)
    config = config_from_web_overlay("xizheng", decoded)
    assert config.global_settings.margin_top == "3cm"
    assert config.global_settings.margin_bottom == "2.5cm"


def test_paper_overlay_accepts_new_scalar_field_from_canonical_detail_without_web_field_list(monkeypatch) -> None:
    details = {
        "global_settings": {"future_field": "template"},
        "style_rules": {},
    }
    mapping = {
        "template_id": "future",
        "name": "Future",
        "version": "1",
        "global_settings": {"future_field": "template"},
        "flow_rules": [],
        "style_rules": {"正文_段落": {"module": "正文", "properties": {}, "extra": {}}},
        "heading_rules": [],
    }
    observed = {}
    monkeypatch.setattr("apps.paper.format_settings.template_details", lambda _id: details)
    monkeypatch.setattr("apps.paper.format_settings.template_mapping", lambda _id: mapping)
    monkeypatch.setattr("apps.paper.format_settings.load_template_config_from_mapping", lambda value, **_kwargs: observed.update(value) or value)
    config_from_web_overlay("future", {"template_id": "future", "global_settings": {"future_field": "changed"}})
    assert observed["global_settings"]["future_field"] == "changed"
    with pytest.raises(PaperWebError, match="论文格式设置无效"):
        config_from_web_overlay("future", {"template_id": "future", "global_settings": {"future_field": 1}})


@pytest.mark.parametrize("template_id", ["xizheng", "science_general"])
@pytest.mark.parametrize(("key", "value", "valid"), [
    ("orientation", "错误方向", False),
    ("margin_top", "错误值", False),
    ("digit_font", "", False),
    ("orientation", "横向", True),
    ("margin_top", "0.7cm", True),
])
def test_paper_sparse_overlay_and_full_profile_agree_on_global_values(tmp_path, template_id, key, value, valid):
    store = PaperProfileStore(tmp_path / "profiles.db")
    full = template_mapping(template_id)
    full["global_settings"][key] = value
    overlay = {"template_id": template_id, "global_settings": {key: value}}
    if not valid:
        with pytest.raises(PaperWebError) as exc:
            config_from_web_overlay(template_id, overlay)
        assert exc.value.code == "PAPER_FORMAT_CONFIG_INVALID"
        with pytest.raises(PaperProfileError, match="PAPER_PROFILE_CONFIG_INVALID"):
            store.create("owner", "自定义", full)
        return
    saved = store.create("owner", "自定义", full)
    _, profile, _ = resolve_paper_profile(store, "owner", saved["profile_id"], saved["revision"])
    assert profile == config_from_web_overlay(template_id, overlay)
    assert getattr(profile.global_settings, key) == value


def test_paper_overlay_and_profile_header_and_inherited_style_share_validation(tmp_path):
    store = PaperProfileStore(tmp_path / "profiles.db")
    full = template_mapping("xizheng")
    header = {"enabled": False, "font_size": "12pt"}
    inherited = {"font": "黑体", "space_before": 0, "bold": False}
    overlay = {
        "template_id": "xizheng",
        "global_settings": {"header": header},
        "style_rules": {"封面字段": {"properties": inherited}},
    }
    full["global_settings"]["header"].update(header)
    full["style_rules"]["封面字段"]["properties"].update(inherited)
    saved = store.create("owner", "自定义", full)
    _, profile, _ = resolve_paper_profile(store, "owner", saved["profile_id"], saved["revision"])
    assert profile == config_from_web_overlay("xizheng", overlay)
    assert profile.global_settings.header_enabled is False
    assert profile.style_rules["封面字段"].properties["space_before"] == 0
    with pytest.raises(PaperError, match="PAPER_PROFILE_CHANGED"):
        resolve_paper_profile(store, "owner", saved["profile_id"], saved["revision"] + 1)
    for values, key, invalid in [(header, "font_size", "-1pt"), (inherited, "font", " ")]:
        original = values[key]
        values[key] = invalid
        with pytest.raises(PaperWebError) as exc:
            config_from_web_overlay("xizheng", overlay)
        assert exc.value.code == "PAPER_FORMAT_CONFIG_INVALID"
        values[key] = original


def test_paper_overlay_rejects_unknown_template_and_unknown_fields() -> None:
    with pytest.raises(FormatConfigRequestError) as mismatch:
        request = upload_request_meta({"X-Format-Mode": "paper", "X-Paper-Template-Id": "xizheng"})
        request["paper_format_config"] = {"template_id": "science_general"}
        validate_requested_processing_mode(None, request, paper_template_validator=validate_template_id)
    assert mismatch.value.code == "PAPER_FORMAT_CONFIG_INVALID"

    with pytest.raises(Exception) as unknown:
        config_from_web_overlay("xizheng", {"template_id": "xizheng", "global_settings": {"unknown": "value"}})
    assert getattr(unknown.value, "code", "") == "PAPER_FORMAT_CONFIG_INVALID"


def test_process_paper_task_uses_paper_service_and_writes_valid_docx(tmp_path: Path) -> None:
    source = tmp_path / "paper.docx"
    _make_paper(source)
    output_path = tmp_path / "outputs" / "task-paper" / "result.docx"

    result = process_paper_task(
        "task-paper",
        str(source),
        "论文.docx",
        "127.0.0.1",
        "pytest",
        None,
        {"paper_template_id": "science_general"},
        paper_service_factory=PaperService,
        **_paper_adapter_kwargs(tmp_path),
    )

    assert result["status"] == "done"
    assert result["error_code"] == ""
    assert result["output_path"] == str(output_path)
    assert output_path.is_file()
    with ZipFile(output_path) as package:
        assert package.testzip() is None
        assert "word/document.xml" in package.namelist()
    rendered = Document(output_path)
    assert "参考文献" in "\n".join(paragraph.text for paragraph in rendered.paragraphs)
    assert result["recognition_summary"]["template_id"] == "science_general"


@pytest.mark.parametrize("template_id", ["science_general", "xizheng"])
def test_paper_web_preserves_equations_and_applies_header_and_fonts(tmp_path, template_id):
    def equation(value):
        math = OxmlElement("m:oMath")
        run = OxmlElement("m:r")
        token = OxmlElement("m:t")
        token.text = value
        run.append(token)
        math.append(run)
        return math

    source = tmp_path / "math.docx"
    _make_paper(source)
    doc = Document(source)
    body = doc.paragraphs[5]
    body.add_run(" ABC123abc\t9")
    body._p.append(equation("x+1"))
    body.add_run("公式后文。")
    display = OxmlElement("m:oMathPara")
    fraction = OxmlElement("m:f")
    for tag, value in (("m:num", "y"), ("m:den", "z-1")):
        child = OxmlElement(tag)
        child.append(equation(value)[0])
        fraction.append(child)
    display.append(OxmlElement("m:oMath"))
    display[0].append(fraction)
    doc.paragraphs[6].insert_paragraph_before()._p.append(display)
    doc.add_table(rows=1, cols=1).cell(0, 0).paragraphs[0]._p.append(equation("sin(t)"))
    doc.save(source)
    assert (6, "") in PaperService().source_physical_paragraphs(source)
    overlay = {
        "template_id": template_id,
        "global_settings": {
            "header": {"enabled": True, "odd_text": "奇数页", "even_text": "偶数页"},
            "western_font": "Calibri", "digit_font": "Arial", "formula_font": "Calibri",
        },
    }
    result = process_paper_task(
        "task-math", str(source), "math.docx", "127.0.0.1", "pytest", None,
        {"paper_template_id": template_id, "paper_format_config": overlay},
        **_paper_adapter_kwargs(tmp_path),
    )
    assert result["status"] == "done"
    output = Document(result["output_path"])
    assert len(output.element.body.xpath(".//m:oMath")) == 3
    assert output.element.body.xpath(".//m:oMathPara/m:oMath/m:f/m:num//m:t/text()") == ["y"]
    assert output.element.body.xpath(".//m:oMathPara/m:oMath/m:f/m:den//m:t/text()") == ["z-1"]
    assert output.element.body.xpath(".//w:tbl//m:oMath//m:t/text()") == ["sin(t)"]
    assert output.settings.element.xpath(".//m:mathFont/@m:val") == ["Calibri"]
    assert output.sections[-1].header.paragraphs[0].text == "奇数页"
    assert output.sections[-1].even_page_header.paragraphs[0].text == "偶数页"
    mixed = next(p for p in output.paragraphs if "ABC123" in p.text)
    assert mixed.text == body.text
    assert mixed._p.xpath("./m:oMath//m:t/text()") == ["x+1"]
    assert mixed._p.xpath("./m:oMath/following-sibling::w:r/w:t/text()") == ["公式后文。"]
    for run in mixed.runs:
        expected = "Arial" if run.text in {"123", "9"} else "Calibri"
        assert run._r.rPr.rFonts.get(qn("w:ascii")) == expected
    assert [r.text for r in mixed.runs if r.text.isdigit()] == ["123", "9"]


def test_process_paper_task_passes_validated_sparse_overlay_to_service(tmp_path: Path) -> None:
    source = tmp_path / "paper.docx"
    _make_paper(source)
    observed = {}

    class Service:
        def format(self, _source, output, template_id, *, config=None):
            observed.update(template_id=template_id, config=config)
            Document().save(output)
            return {"paragraph_count": 0, "heading_count": 0}

    result = process_paper_task(
        "task-paper-overlay",
        str(source),
        "论文.docx",
        "127.0.0.1",
        "pytest",
        None,
        {
            "paper_template_id": "xizheng",
            "paper_format_config": {
                "template_id": "xizheng",
                "style_rules": {"正文_段落": {"properties": {"font_size": "五号"}}},
            },
        },
        paper_service_factory=Service,
        **_paper_adapter_kwargs(tmp_path),
    )

    assert result["status"] == "done"
    assert observed["template_id"] == "xizheng"
    assert observed["config"].style_rules["正文_段落"].properties["font_size"] == "五号"


def test_paper_adapter_reports_missing_template_without_running_service(tmp_path: Path) -> None:
    source = tmp_path / "paper.docx"
    _make_paper(source)

    def unexpected_service() -> PaperService:
        raise AssertionError("PaperService must not run without a template")

    result = process_paper_task(
        "task-missing-template",
        str(source),
        "论文.docx",
        "127.0.0.1",
        "pytest",
        None,
        {},
        paper_service_factory=unexpected_service,
        **_paper_adapter_kwargs(tmp_path),
    )

    assert result["status"] == "error"
    assert result["error_code"] == "PAPER_TEMPLATE_REQUIRED"
    assert result["output_path"] == ""


def test_paper_template_route_is_dispatched_by_unified_web_handler() -> None:
    class Handler:
        def __init__(self) -> None:
            self.called = False

        def _handle_paper_templates(self) -> None:
            self.called = True

        def send_error(self, _status: int) -> None:
            raise AssertionError("paper template route should be recognized")

    handler = Handler()
    dispatch_get(handler, object(), "/paper/templates")
    assert handler.called is True


def test_paper_template_list_failure_is_logged_and_keeps_safe_response(caplog) -> None:
    from types import SimpleNamespace

    responses = []
    handler = SimpleNamespace(
        _json_error=lambda code, message, status: responses.append((code, message, status))
    )

    with caplog.at_level(logging.DEBUG, logger="docx_tool.web.paper"):
        handle_paper_templates(
            handler,
            list_templates=lambda: (_ for _ in ()).throw(RuntimeError("private template path")),
        )

    assert responses == [("PAPER_TEMPLATE_LIST_FAILED", "论文模板暂时无法加载，请稍后刷新重试", 503)]
    failure = next(record for record in caplog.records if getattr(record, "event", "") == "web.paper.templates.list.failed")
    assert failure.error_type == "RuntimeError"
    assert failure.exception_chain == "RuntimeError"
    assert "private template path" not in caplog.text
