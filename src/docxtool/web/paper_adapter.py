"""Thin Web adapter for the independent paper formatting application."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Callable, Mapping

from apps.paper import PaperError, PaperService
from apps.paper.format_settings import resolve_paper_overlay
from apps.paper.templates import DEFAULT_PAPER_TEMPLATE_ID, list_templates, load_template, template_details
from docxtool.document.diagnostics import log_event


PAPER_ERROR_MESSAGES = {
    "PAPER_TEMPLATE_REQUIRED": "请选择论文模板后再开始排版",
    "PAPER_TEMPLATE_NOT_FOUND": "所选论文模板不可用，请重新选择",
    "PAPER_TEMPLATE_INVALID": "所选论文模板不可用，请重新选择",
    "PAPER_DOCX_REQUIRED": "文件格式不支持，请上传 .docx 文件",
    "PAPER_INPUT_NOT_FOUND": "上传的论文文件不可用，请重新上传",
    "PAPER_IMPORT_FAILED": "暂时无法识别该文档的论文结构，请检查文件内容后重试",
    "PAPER_RENDER_FAILED": "论文排版失败，请稍后重试",
    "PAPER_TASK_FAILED": "论文排版失败，请稍后重试",
    "PAPER_TEMPLATE_LIST_FAILED": "论文模板暂时无法加载，请稍后刷新重试",
    "PAPER_FORMAT_CONFIG_INVALID": "论文格式设置无效，请检查后重试",
    "PAPER_FORMAT_CONFIG_TOO_LARGE": "论文格式设置内容过大，请减少修改项后重试",
}


class PaperWebError(RuntimeError):
    """Safe Web-facing paper error with no raw exception or local path."""

    def __init__(self, code: str, message: str | None = None, *, status: int = 400) -> None:
        self.code = code
        self.message = message or PAPER_ERROR_MESSAGES.get(code, PAPER_ERROR_MESSAGES["PAPER_TASK_FAILED"])
        self.status = status
        super().__init__(self.message)


def list_web_templates() -> dict[str, object]:
    """Return the path-free public template catalog and its canonical rules."""
    try:
        entries = list_templates()
    except PaperError as exc:
        raise PaperWebError("PAPER_TEMPLATE_LIST_FAILED", status=503) from exc
    public_templates = []
    for entry in entries:
        template_id = str(entry.get("template_id", "") or "").strip()
        name = str(entry.get("name", "") or "").strip()
        if not template_id or not name:
            raise PaperWebError("PAPER_TEMPLATE_LIST_FAILED", status=503)
        public_templates.append(
            {
                "id": template_id,
                "name": name,
                "description": "内置论文格式模板，可用于在线论文排版。",
                "details": _template_details_for_web(template_id),
            }
        )
    return {
        "default_template_id": DEFAULT_PAPER_TEMPLATE_ID,
        "templates": public_templates,
    }


def _template_details_for_web(template_id: str) -> dict:
    """Load one canonical template detail and keep catalog failures stable."""
    try:
        return template_details(template_id)
    except PaperError as exc:
        raise PaperWebError("PAPER_TEMPLATE_LIST_FAILED", status=503) from exc


def validate_template_id(template_id: object) -> None:
    """Validate one Web template ID through ``apps.paper.templates``."""
    if not isinstance(template_id, str) or not template_id.strip():
        raise PaperWebError("PAPER_TEMPLATE_REQUIRED")
    try:
        load_template(template_id.strip())
    except PaperError as exc:
        code = str(getattr(exc, "code", "PAPER_TEMPLATE_NOT_FOUND") or "PAPER_TEMPLATE_NOT_FOUND")
        if code not in {"PAPER_TEMPLATE_INVALID", "PAPER_TEMPLATE_NOT_FOUND", "PAPER_TEMPLATE_REQUIRED"}:
            code = "PAPER_TEMPLATE_NOT_FOUND"
        raise PaperWebError(code) from exc


def config_from_web_overlay(template_id: str, overlay: object):
    """Translate a rejected Paper overlay into the Web request error contract."""
    try:
        return resolve_paper_overlay(template_id, overlay)
    except PaperError as exc:
        raise PaperWebError("PAPER_FORMAT_CONFIG_INVALID") from exc


def public_error_for(exc: BaseException, *, default_code: str = "PAPER_TASK_FAILED") -> PaperWebError:
    """Map an internal paper failure to a stable, safe browser-facing error."""
    code = str(getattr(exc, "code", "") or "")
    if code not in PAPER_ERROR_MESSAGES:
        code = default_code
    status = 503 if code == "PAPER_TEMPLATE_LIST_FAILED" else 400
    return PaperWebError(code, status=status)


def _error_result(
    *,
    log_filename: str,
    log_path: str,
    duration_s: float,
    code: str,
    paragraphs: int = 0,
    headings: int = 0,
) -> dict[str, object]:
    message = PAPER_ERROR_MESSAGES.get(code, PAPER_ERROR_MESSAGES["PAPER_TASK_FAILED"])
    return {
        "status": "error",
        "log_filename": log_filename,
        "log_path": log_path,
        "output_dir": "",
        "output_filename": "",
        "output_path": "",
        "duration_s": duration_s,
        "duration_ms": int(duration_s * 1000),
        "doc_mode": "paper",
        "paragraphs": paragraphs,
        "headings": headings,
        "body": max(paragraphs - headings, 0),
        "error": "",
        "error_code": code,
        "error_message": message,
        "recognition_summary": {},
    }


def process_paper_task(
    task_id: str,
    input_path: str,
    orig_name: str,
    ip: str,
    ua: str,
    format_config: dict | None,
    request_meta: dict | None,
    *,
    log_dir: str,
    output_root_dir: str,
    paper_service_factory: Callable[[], PaperService] = PaperService,
    make_document_log_path: Callable[..., str],
    set_context_log_path: Callable[[str], object],
    reset_context_log_path: Callable[[object], None],
    task_output_dir: Callable[[str], str],
    task_output_path: Callable[[str], str],
    ensure_path_within: Callable[[str, str], str],
    safe_file_identifier: Callable[[str], str],
    safe_download_filename: Callable[[str, str | None], str],
    logger,
    now: Callable[[], float] = time.time,
) -> dict[str, object]:
    """Run ``PaperService.format`` and normalize it to the Web task result contract."""
    del format_config, ip, ua
    started = now()
    request_meta = dict(request_meta or {})
    template_id = str(request_meta.get("paper_template_id", "") or "").strip()
    log_path = make_document_log_path("paper", log_dir=log_dir, suffix=task_id[:8])
    log_filename = os.path.basename(log_path)
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    with open(log_path, "a", encoding="utf-8"):
        pass
    token = set_context_log_path(log_path)
    file_id = safe_file_identifier(orig_name)
    try:
        log_event(
            logger,
            20,
            "paper.process.start",
            "开始处理论文排版任务",
            module="web",
            component="paper",
            fields={"task_id": task_id[:8], "file_id": file_id},
        )
        if not template_id:
            return _error_result(
                log_filename=log_filename,
                log_path=log_path,
                duration_s=round(now() - started, 2),
                code="PAPER_TEMPLATE_REQUIRED",
            )
        validate_template_id(template_id)
        output_dir = ensure_path_within(output_root_dir, task_output_dir(task_id))
        os.makedirs(output_dir, exist_ok=True)
        output_path = ensure_path_within(output_dir, task_output_path(task_id))
        config = config_from_web_overlay(template_id, request_meta.get("paper_format_config"))
        service_result = paper_service_factory().format(input_path, output_path, template_id, config=config)
        if not isinstance(service_result, Mapping) or not Path(output_path).is_file():
            raise PaperWebError("PAPER_RENDER_FAILED")
        paragraphs = int(service_result.get("paragraph_count", 0) or 0)
        headings = int(service_result.get("heading_count", 0) or 0)
        duration = round(now() - started, 2)
        log_event(
            logger,
            20,
            "paper.process.complete",
            "论文排版任务完成",
            module="web",
            component="paper",
            fields={
                "task_id": task_id[:8],
                "file_id": file_id,
                "paragraph_count": paragraphs,
                "heading_count": headings,
                "duration_ms": int(duration * 1000),
            },
        )
        return {
            "status": "done",
            "log_filename": log_filename,
            "log_path": log_path,
            "output_dir": output_dir,
            "output_filename": safe_download_filename(orig_name, "_论文排版"),
            "output_path": output_path,
            "duration_s": duration,
            "duration_ms": int(duration * 1000),
            "doc_mode": "paper",
            "paragraphs": paragraphs,
            "headings": headings,
            "body": max(paragraphs - headings, 0),
            "error": "",
            "error_code": "",
            "error_message": "",
            "recognition_summary": {
                "recognition_mode": "authoritative",
                "result_applied": True,
                "paragraph_count": paragraphs,
                "heading_count": headings,
                "template_id": template_id,
                "needs_review_count": 0,
                "review_items": [],
            },
        }
    except Exception as exc:
        error = public_error_for(exc)
        duration = round(now() - started, 2)
        log_event(
            logger,
            40,
            "paper.process.failed",
            "论文排版任务失败",
            module="web",
            component="paper",
            fields={
                "task_id": task_id[:8],
                "file_id": file_id,
                "error_code": error.code,
                "error_type": type(exc).__name__,
                "duration_ms": int(duration * 1000),
            },
            error=exc,
        )
        return _error_result(
            log_filename=log_filename,
            log_path=log_path,
            duration_s=duration,
            code=error.code,
        )
    finally:
        reset_context_log_path(token)


__all__ = [
    "PAPER_ERROR_MESSAGES",
    "PaperWebError",
    "config_from_web_overlay",
    "list_web_templates",
    "process_paper_task",
    "public_error_for",
    "validate_template_id",
]
