"""Shared application logging implementation.

该模块只负责 logger、handler 和文档上下文日志，不依赖格式配置或文档
识别/渲染模块，避免日志适配器反向加载排版配置。
"""

from __future__ import annotations

import contextvars
import logging
import os as _os
import re
import sys
import time
from datetime import datetime
from logging.handlers import RotatingFileHandler
from threading import RLock
from typing import Any, Mapping, Optional

from docxtool.logging_evidence import exception_chain, failure_description, failure_facts


def _report_log_output_failure(channel: str) -> None:
    """Use stderr directly: the failed log sink must not log recursively."""
    error = sys.exc_info()[1]
    if error is None or sys.stderr is None:
        return
    facts = failure_facts(error)
    try:
        sys.stderr.write(
            "【警告】【日志输出】" + channel + "写入失败；" + failure_description(error)
            + " | exception_chain=" + facts["exception_chain"] + "\n"
        )
    except (OSError, ValueError):
        # stderr can be closed or unavailable in desktop hosts.
        pass


class SharingSafeRotatingFileHandler(RotatingFileHandler):
    """Keep writing when Windows temporarily locks a file needed for rollover.

    Only Windows sharing violations (WinError 32/33) defer the rename. All
    unrelated filesystem failures propagate through normal logging handling.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._retry_after = 0.0

    def handleError(self, record):
        _report_log_output_failure("轮转日志")

    def shouldRollover(self, record):
        if time.monotonic() < self._retry_after:
            return False
        return super().shouldRollover(record)

    def doRollover(self):
        try:
            super().doRollover()
        except OSError as exc:
            if getattr(exc, "winerror", None) not in (32, 33):
                raise
            # RotatingFileHandler has already closed the stream before rename.
            # Reopen so the triggering log record is still written.
            if self.stream is None:
                self.stream = self._open()
            self._retry_after = time.monotonic() + 5.0
        else:
            self._retry_after = 0.0


LOGGER_NAME = "docx_tool"
LOG_FORMAT = "%(asctime)s [%(levelname)-5s] %(message)s"
LOG_TO_FILE = True
_LOG_DIR: Optional[str] = None
_FILE_HANDLER: Optional[logging.Handler] = None
_CONTEXT_FILE_HANDLER: Optional[logging.Handler] = None
_CURRENT_LOG_PATH: Optional[str] = None
_CONTEXT_LOG_PATH = contextvars.ContextVar("docx_tool_context_log_path", default="")
_CONTEXT_LOG_SINK = contextvars.ContextVar("docx_tool_context_log_sink", default=None)
_MAX_LOG_BYTES = 5 * 1024 * 1024
_LOG_BACKUP_COUNT = 5

_MODULE_CN_LABELS = {
    "core": "核心处理",
    "engine": "排版渲染",
    "exporter": "文档导出",
    "importer": "文档导入",
    "normalization": "结构规范化",
    "paper": "论文排版",
    "reader": "阅读器",
    "recognition": "结构识别",
    "security": "安全检查",
    "segmentation": "文档分段",
    "web": "网页服务",
    "wps": "WPS 宿主",
}

_MODULE_LABELS = {
    "core": "CORE",
    "engine": "ENGINE",
    "exporter": "EXPORT",
    "importer": "IMPORT",
    "normalization": "NORMALIZATION",
    "paper": "PAPER",
    "reader": "READER",
    "recognition": "RECOGNITION",
    "security": "SECURITY",
    "segmentation": "SEGMENTATION",
    "web": "WEB",
    "wps": "WPS",
}
_SAFE_EVENT_FIELDS = frozenset(
    {
        "book_id_short",
        "candidate_count",
        "component",
        "document_id",
        "document_mode",
        "duration_ms",
        "error_code",
        "error_type",
        "exception_chain",
        "from_version",
        "to_version",
        "exception_errno",
        "http_status",
        "http_method",
        "stage",
        "source_file_present",
        "output_file_present",
        "config_provided",
        "task_short",
        "operation_id_short",
        "timeout_seconds",
        "size_bytes",
        "limit_bytes",
        "written_bytes",
        "source_bytes",
        "chunk_count",
        "chapter_count",
        "operation_kind",
        "builtin_template",
        "file_encoding",
        "queue_depth_observed",
        "event",
        "file_id",
        "page_count",
        "paragraph_count",
        "processing_strategy",
        "recognition_mode",
        "recognized_count",
        "request_id",
        "paragraph_index",
        "original_text_length",
        "rendered_text_length",
        "source_inline_body_start",
        "rendered_inline_body_start",
        "period_index",
        "body_text_length",
        "run_count_before",
        "run_count_after",
        "run_style_signature",
        "split_applied",
        "strict_preservation",
        "heading_font",
        "body_font",
        "heading_size_pt",
        "body_size_pt",
        "heading_bold",
        "body_bold",
        "offset_corrected",
        "section_count",
        "segment_count",
        "status",
        "structure_issue_codes",
        "structure_issue_count",
        "structure_node_count",
        "subcomponent",
        "table_count",
        "task_id",
        "warning_count",
        "heading_count",
        "attachment_count",
    }
)
_SAFE_EVENT_VALUE_TYPES = (str, int, float, bool, type(None))


def _safe_log_value(value: Any) -> str:
    return str(value).replace("\r", " ").replace("\n", " ")[:240]


def _human_label(module: str) -> str:
    return _MODULE_CN_LABELS.get(module.lower(), "运行记录")


def _human_prefix(record: logging.LogRecord, module: str) -> str:
    severity = ""
    if record.levelno >= logging.CRITICAL:
        severity = "【严重错误】"
    elif record.levelno >= logging.ERROR:
        severity = "【错误】"
    elif record.levelno >= logging.WARNING:
        severity = "【警告】"
    return severity + "【" + _human_label(module) + "】"


def _logger_parts(record: logging.LogRecord) -> tuple[str, str]:
    module = str(getattr(record, "docxtool_module", "") or "").strip().lower()
    component = str(getattr(record, "component", "") or "").strip().lower()
    subcomponent = str(getattr(record, "subcomponent", "") or "").strip()
    if not module:
        parts = record.name.split(".")
        if len(parts) > 1 and parts[0] == LOGGER_NAME:
            module = parts[1]
            if not subcomponent and len(parts) > 2:
                subcomponent = ".".join(parts[2:])
    if not module:
        module = "core"
    if component and not subcomponent:
        subcomponent = component
    return _MODULE_LABELS.get(module, module.upper()), subcomponent


class OneClickFormatFormatter(logging.Formatter):
    """Render stable module/event logs without exposing Python logger names."""

    def __init__(self) -> None:
        super().__init__(LOG_FORMAT)

    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        module, subcomponent = _logger_parts(record)
        # Human-readable logs lead with Chinese; keep original event tokens and
        # all safe fields on the right for grep, diagnostics, and old consumers.
        if getattr(record, "wps_component", None) or message.startswith("[WPS]["):
            # WPS events are already shaped by its own allowlisted adapter.
            rendered = message
        else:
            prefix = f"[{module}]"
            if subcomponent:
                prefix += f"[{subcomponent}]"
            paper_payload = getattr(record, "paper_event", None)
            if isinstance(paper_payload, dict):
                event = str(paper_payload.get("event", "") or "").strip()
                message = _paper_human_event(event)
                # Only a bounded fixed domain-owned reason may enter the human log.
                reason = paper_payload.get("reason_summary")
                if isinstance(reason, str) and reason and len(reason) <= 240:
                    message += "；" + _safe_log_value(reason)
            else:
                event = str(getattr(record, "event", "") or "").strip()
            machine = f"{prefix} {event}" if event else prefix
            if not event and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", message):
                # Legacy callers sometimes use the event key as the message.
                # Keep that key searchable while showing Chinese first.
                rendered = f"记录事件 | {prefix} {message}"
            else:
                rendered = f"{message} | {machine}"

            context = []
            for key in sorted(_SAFE_EVENT_FIELDS - {"component", "event", "subcomponent"}):
                value = getattr(record, key, None)
                if value is not None:
                    context.append(f"{key}={_safe_log_value(value)}")
            if isinstance(paper_payload, dict):
                for key in sorted(_SAFE_EVENT_FIELDS - {"component", "event", "subcomponent"}):
                    value = paper_payload.get(key)
                    if isinstance(value, _SAFE_EVENT_VALUE_TYPES) and value is not None:
                        item = f"{key}={_safe_log_value(value)}"
                        if item not in context:
                            context.append(item)
            if context:
                rendered += " | " + " ".join(context)

        head, separator, tail = rendered.partition(" | ")
        human_module = "wps" if getattr(record, "wps_component", None) or message.startswith("[WPS][") else module.lower()
        # A machine error_code is not a diagnosis; never promote it into
        # the human-facing summary. Preserve existing technical fields at tail.
        rendered = f"{_human_prefix(record, human_module)}{head}"
        if separator:
            rendered += separator + tail

        timestamp = self.formatTime(record, self.datefmt)
        return f"{timestamp} [{record.levelname:<5}] {rendered}"


_PAPER_EVENT_TERMS = {
    "paper": "论文", "template": "模板", "analysis": "分析",
    "import": "导入", "recognition": "识别", "normalize": "规范化",
    "render": "排版渲染", "shadow": "影子诊断", "layout": "布局",
    "plan_layout": "布局规划", "apply_numbering": "处理编号",
    "apply_styles": "应用样式", "read_docx": "读取 DOCX",
    "write_docx": "写入 DOCX", "config": "配置",
    "classify_document": "文档分类", "toc": "目录",
    "footnote": "脚注", "endnote": "尾注", "style": "样式",
}
_PAPER_ACTIONS = {
    "start": "开始", "started": "开始", "done": "完成",
    "complete": "完成", "completed": "完成", "loaded": "完成",
    "failed": "失败", "skipped": "跳过", "difference": "发现差异",
    "diagnostic": "现场诊断",
}


def _paper_human_event(event: str) -> str:
    """Translate known lifecycle words; do not invent root-cause facts."""
    parts = event.split(".")
    action = _PAPER_ACTIONS.get(parts[-1]) if parts else None
    nouns = [_PAPER_EVENT_TERMS.get(part, "") for part in parts[:-1]]
    if action and any(nouns):
        return "".join(part for part in nouns if part) + action
    return "论文步骤记录"


_FAILURE_DIAGNOSTIC_MARKER = "_docxtool_failure_diagnostic_logged"


def failure_diagnostic_logged(error: BaseException) -> bool:
    """Return whether this exception or its causal chain already has safe evidence."""
    for item in exception_chain(error):
        try:
            if getattr(item, _FAILURE_DIAGNOSTIC_MARKER, False):
                return True
        except Exception:
            continue
    return False


def mark_failure_diagnostic_logged(error: BaseException) -> None:
    for item in exception_chain(error):
        try:
            setattr(item, _FAILURE_DIAGNOSTIC_MARKER, True)
        except Exception:
            continue


def log_failure_evidence(
    logger: logging.Logger,
    event: str,
    error: BaseException,
    *,
    module: str,
    component: str = "",
    fields: Optional[Mapping[str, Any]] = None,
) -> None:
    """Emit an additional, private-data-free DEBUG observation at its owner."""
    facts: dict[str, Any] = dict(fields or {})
    facts.update(failure_facts(error))
    log_event(
        logger, logging.DEBUG, event,
        "失败现场诊断：" + failure_description(error) + "；已记录阶段和异常链",
        module=module, component=component, fields=facts,
    )
    mark_failure_diagnostic_logged(error)


def log_event(
    logger: logging.Logger,
    level: int,
    event: str,
    message: str,
    *,
    module: str,
    component: str = "",
    fields: Optional[Mapping[str, Any]] = None,
    error: Optional[BaseException] = None,
    exc_info: bool = False,
) -> None:
    """Emit a safe lifecycle event and a redacted cause-chain diagnostic.

    The legacy exc_info argument remains accepted for source compatibility,
    but ordinary application logs never retain or render Python tracebacks.
    """
    safe_fields: dict[str, Any] = dict(fields or {})
    if error is not None:
        safe_fields.update(failure_facts(error))
    extra: dict[str, Any] = {
        "event": str(event),
        "docxtool_module": str(module),
    }
    if component:
        extra["component"] = str(component)
    for key, value in safe_fields.items():
        if key in _SAFE_EVENT_FIELDS and isinstance(value, _SAFE_EVENT_VALUE_TYPES):
            extra[key] = value
    log_method = getattr(logger, "log", None)
    if callable(log_method):
        if error is not None:
            diagnostic_extra = dict(extra)
            diagnostic_extra["event"] = str(event) + ".diagnostic"
            log_method(
                logging.DEBUG,
                "失败现场诊断：" + failure_description(error) + "；已记录阶段和异常链",
                extra=diagnostic_extra,
                exc_info=False,
            )
        # Ignore the legacy exc_info flag; safe type-chain evidence replaces raw stacks.
        log_method(level, message, extra=extra, exc_info=False)
    else:
        # Preserve compatibility with the long-standing injected upload logger
        # interface (info/warning only); retain the event key and human context.
        fallback_name = "warning" if level >= logging.WARNING else "info"
        fallback = getattr(logger, fallback_name, None)
        if callable(fallback):
            fallback_message = message
            if error is not None:
                facts = failure_facts(error)
                exception_chain = str(facts.get("exception_chain") or type(error).__name__)
                fallback_message += (
                    "；" + failure_description(error) + "；异常类型链=" + exception_chain
                )
            fallback(f"{fallback_message} | [{module.upper()}][{component}] {event}")
    if error is not None:
        mark_failure_diagnostic_logged(error)


def _sanitize_log_stem(filepath: str) -> str:
    """Return a Windows-safe log filename stem while preserving readable Chinese."""
    stem = _os.path.splitext(_os.path.basename(str(filepath or "")))[0].strip()
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", stem)
    stem = re.sub(r"\s+", " ", stem).strip(" ._")
    return (stem or "document")[:80]


def _build_document_log_path(
    filepath: str,
    log_dir: str = None,
    timestamp: str = None,
    suffix: str = "",
) -> str:
    root = log_dir or _LOG_DIR or _os.path.join(_os.getcwd(), "logs")
    ts = timestamp or datetime.now().strftime("%Y%m%d_%H%M%S")
    stem = _sanitize_log_stem(filepath)
    safe_suffix = _sanitize_log_stem(suffix) if suffix else ""
    suffix_part = f"_{safe_suffix}" if safe_suffix else ""
    return _os.path.join(root, f"{ts}_{stem}{suffix_part}.log")


def make_document_log_path(
    filepath: str,
    log_dir: str = None,
    suffix: str = "",
) -> str:
    """Build a per-document log path without changing active handlers."""
    return _build_document_log_path(filepath, log_dir=log_dir, suffix=suffix)


def _append_context_line(log_path: str, message: str) -> None:
    _os.makedirs(_os.path.dirname(log_path), exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as file:
        file.write(message + "\n")


class _ContextLogSink:
    """One immediately flushed file per document operation.

    Copied contexts may share this operation, so serialize writes and close.
    A copied context that outlives its owner still uses the original one-shot
    append path; it cannot retain or reopen the closed operation handle.
    """

    def __init__(self, path: str):
        self.path = path
        self._stream = None
        self._closed = False
        self._lock = RLock()

    def write(self, message: str) -> None:
        with self._lock:
            if self._closed:
                _append_context_line(self.path, message)
                return
            if self._stream is None:
                _os.makedirs(_os.path.dirname(self.path), exist_ok=True)
                self._stream = open(self.path, "a", encoding="utf-8")
            try:
                self._stream.write(message + "\n")
                self._stream.flush()
            except (OSError, ValueError):
                # Let the existing handler report the original failure. Do
                # not replay an uncertain write or keep an unusable stream.
                stream, self._stream = self._stream, None
                try:
                    stream.close()
                except (OSError, ValueError):
                    _report_log_output_failure("文档日志关闭")
                raise

    def close(self) -> None:
        with self._lock:
            self._closed = True
            stream, self._stream = self._stream, None
            if stream is not None:
                stream.close()


class _ContextFileHandler(logging.Handler):
    """Write records to the log path stored in the current execution context."""

    def __init__(self):
        super().__init__(logging.DEBUG)
        self.setFormatter(OneClickFormatFormatter())

    def emit(self, record):
        log_path = _CONTEXT_LOG_PATH.get("")
        if not log_path:
            return
        try:
            msg = self.format(record)
            sink = _CONTEXT_LOG_SINK.get()
            if sink is not None and sink.path == log_path:
                sink.write(msg)
            else:
                _append_context_line(log_path, msg)
        except Exception:
            _report_log_output_failure("文档日志")


class _BelowWarningFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno < logging.WARNING


def _ensure_console_handler(target: logging.Logger) -> None:
    if any(
        isinstance(handler, logging.StreamHandler)
        and not isinstance(handler, logging.FileHandler)
        for handler in target.handlers
    ):
        return
    target.setLevel(logging.DEBUG)
    formatter = OneClickFormatFormatter()
    normal_handler = logging.StreamHandler(sys.stdout)
    normal_handler.setLevel(logging.DEBUG)
    normal_handler.addFilter(_BelowWarningFilter())
    normal_handler.setFormatter(formatter)
    target.addHandler(normal_handler)
    problem_handler = logging.StreamHandler(sys.stderr)
    problem_handler.setLevel(logging.WARNING)
    problem_handler.setFormatter(formatter)
    target.addHandler(problem_handler)


def _ensure_context_file_handler(target: logging.Logger) -> None:
    global _CONTEXT_FILE_HANDLER
    if _CONTEXT_FILE_HANDLER is not None:
        return
    _CONTEXT_FILE_HANDLER = _ContextFileHandler()
    target.addHandler(_CONTEXT_FILE_HANDLER)


def _set_file_handler(log_path: str) -> str:
    global _FILE_HANDLER, _CURRENT_LOG_PATH
    target = logging.getLogger(LOGGER_NAME)
    _ensure_console_handler(target)
    if _FILE_HANDLER is not None:
        _close_file_handler()
    _os.makedirs(_os.path.dirname(log_path), exist_ok=True)
    handler = SharingSafeRotatingFileHandler(
        log_path,
        maxBytes=_MAX_LOG_BYTES,
        backupCount=_LOG_BACKUP_COUNT,
        encoding="utf-8",
    )
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(OneClickFormatFormatter())
    target.addHandler(handler)
    _FILE_HANDLER = handler
    _CURRENT_LOG_PATH = log_path
    return log_path


def _close_file_handler() -> None:
    """Remove and close the process-owned global file handler."""
    global _FILE_HANDLER, _CURRENT_LOG_PATH
    handler = _FILE_HANDLER
    if handler is None:
        _CURRENT_LOG_PATH = None
        return
    target = logging.getLogger(LOGGER_NAME)
    if handler in target.handlers:
        target.removeHandler(handler)
    try:
        handler.close()
    finally:
        _FILE_HANDLER = None
        _CURRENT_LOG_PATH = None


def configure_logging(log_dir: str, to_file: bool = True) -> None:
    """设置日志输出目录和文件开关（Web 服务启动时调用一次）。"""
    global LOG_TO_FILE, _LOG_DIR
    previous_log_dir = _LOG_DIR
    LOG_TO_FILE = to_file
    _LOG_DIR = log_dir
    if not to_file:
        _close_file_handler()
    elif (
        _FILE_HANDLER is not None
        and previous_log_dir
        and _os.path.normcase(_os.path.abspath(previous_log_dir))
        != _os.path.normcase(_os.path.abspath(log_dir))
    ):
        _close_file_handler()


def get_logger(name: str = LOGGER_NAME) -> logging.Logger:
    """获取统一 logger：控制台全级 + 文件 DEBUG（如果开关开启）。"""
    global _FILE_HANDLER
    target_name = str(name or LOGGER_NAME)
    if target_name != LOGGER_NAME and not target_name.startswith(f"{LOGGER_NAME}."):
        target_name = f"{LOGGER_NAME}.{target_name}"
    root_logger = logging.getLogger(LOGGER_NAME)
    _ensure_console_handler(root_logger)
    _ensure_context_file_handler(root_logger)
    if LOG_TO_FILE and _LOG_DIR and _FILE_HANDLER is None:
        try:
            log_path = _os.path.join(_LOG_DIR, "一键排版工具.log")
            _set_file_handler(log_path)
            root_logger.info(f"日志文件: {log_path}")
        except Exception as exc:
            root_logger.warning(f"无法创建日志文件: {exc}")
    elif not LOG_TO_FILE and _FILE_HANDLER is not None:
        _close_file_handler()
    return logging.getLogger(target_name)


def start_document_log(filepath: str, suffix: str = "") -> str:
    """Switch file logging to a per-document log and return the log path."""
    if not LOG_TO_FILE:
        return ""
    log_path = _build_document_log_path(filepath, suffix=suffix)
    try:
        _set_file_handler(log_path)
        logging.getLogger(LOGGER_NAME).info(f"[日志] 文档日志: {log_path}")
        return log_path
    except Exception as exc:
        logging.getLogger(LOGGER_NAME).warning(f"[日志] 文档日志创建失败: {exc}")
        return ""


def set_context_log_path(log_path: str):
    """Route this operation's logs; return an opaque restoration token."""
    path = log_path or ""
    sink = _ContextLogSink(path) if path else None
    return _CONTEXT_LOG_PATH.set(path), _CONTEXT_LOG_SINK.set(sink), sink


def reset_context_log_path(token) -> None:
    """Restore the previous context and close only this operation's sink."""
    path_token, sink_token, sink = token
    _CONTEXT_LOG_SINK.reset(sink_token)
    _CONTEXT_LOG_PATH.reset(path_token)
    if sink is not None:
        try:
            sink.close()
        except (OSError, ValueError):
            _report_log_output_failure("文档日志关闭")


def close_file_log() -> None:
    """Close the active file log handler. Mainly useful for tests and shutdown."""
    _close_file_handler()


logger = get_logger()


__all__ = [
    "LOG_FORMAT",
    "LOGGER_NAME",
    "close_file_log",
    "configure_logging",
    "get_logger",
    "log_event",
    "logger",
    "make_document_log_path",
    "reset_context_log_path",
    "set_context_log_path",
    "start_document_log",
]
