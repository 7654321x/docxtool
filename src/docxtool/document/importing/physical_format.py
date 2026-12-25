"""DOCX run 和段落格式的物理事实读取。"""

from __future__ import annotations

import logging
from typing import Any

from docx.oxml.ns import qn

from docxtool.document.diagnostics.logging import log_event
from docxtool.document.effective_format import ParagraphFormatContext, resolve_effective_run_format
from docxtool.document.models import SourceRun
from docxtool.document.text.source_locator import apply_segment_format_features


_LOGGER = logging.getLogger("docx_tool.document.import.physical_format")


def apply_physical_format_features(paragraph, features: Any) -> None:
    """把现有 run 与段落格式事实写入 ``ParagraphFeatures``。

    复用当前段落的物理原文和样式继承链。逐个读取 run 的直接格式与位置，
    空白 run 只推进原文游标。段落处理完毕后丢弃解析上下文。
    """
    source_runs: list[SourceRun] = []
    source_cursor = 0
    first_run_seen = False
    runs = paragraph.runs
    if runs:
        context = ParagraphFormatContext(paragraph)
        # The locator holds this exact, unstripped paragraph. Calling
        # paragraph.text for every run rebuilds the entire string each time.
        raw_text = features.source_physical_text
        for run in runs:
            run_text = run.text or ""
            run_start = source_cursor
            run_end = run_start + len(run_text)
            source_cursor = run_end
            if not run_text.strip():
                continue
            try:
                effective = resolve_effective_run_format(run, paragraph, context)
                run_font = effective.east_asia_font_name or effective.ascii_font_name or ""
                run_size = effective.font_size_pt
                if raw_text.startswith(run_text, run_start):
                    source_runs.append(SourceRun(
                        start=run_start,
                        end=run_end,
                        font_name=run_font,
                        east_asia_font_name=effective.east_asia_font_name,
                        ascii_font_name=effective.ascii_font_name,
                        font_size_pt=float(run_size) if run_size is not None else None,
                        bold=effective.bold,
                        italic=effective.italic,
                        underline=effective.underline,
                        explicit=effective.explicit,
                        inherited=effective.inherited,
                        known=effective.known,
                        format_sources=effective.sources,
                        format_warnings=effective.warnings,
                    ))
                if not first_run_seen:
                    features.first_run_font_name = run_font
                    features.first_run_font_size_pt = run_size
                    features.first_run_bold = effective.bold is True
                    first_run_seen = True
            except (AttributeError, TypeError, ValueError) as exc:
                log_event(
                    _LOGGER,
                    logging.WARNING,
                    "document.import.physical_format.read.failed",
                    "读取 Word 段落 run 格式事实失败，已跳过该 run",
                    module="document",
                    component="import",
                    fields={"stage": "run_format"},
                    error=exc,
                )
                continue
    features.source_run_spans = tuple(source_runs)
    apply_segment_format_features(features, features, 0, len(features.source_physical_text))

    features.page_break_before = bool(paragraph.paragraph_format.page_break_before)

    try:
        if paragraph.alignment is not None:
            features.alignment = str(paragraph.alignment).split(".")[-1].lower()
    except Exception as exc:
        log_event(
            _LOGGER,
            logging.WARNING,
            "document.import.physical_format.read.failed",
            "读取 Word 段落对齐事实失败",
            module="document",
            component="import",
            fields={"stage": "paragraph_alignment"},
            error=exc,
        )

    try:
        indent = paragraph.paragraph_format.first_line_indent
        if indent is not None:
            features.first_line_indent = float(indent / 360000)
            features.first_line_indent_known = True
    except Exception as exc:
        log_event(
            _LOGGER,
            logging.WARNING,
            "document.import.physical_format.read.failed",
            "读取 Word 段落缩进事实失败",
            module="document",
            component="import",
            fields={"stage": "paragraph_indent"},
            error=exc,
        )

    properties = paragraph._p.pPr
    indent_element = properties.find(qn("w:ind")) if properties is not None else None
    raw_first_line = (
        indent_element.get(qn("w:firstLine")) if indent_element is not None else None
    )
    if raw_first_line is not None:
        try:
            features.explicit_first_line_indent_twips = int(raw_first_line)
            features.first_line_indent_known = True
        except ValueError as exc:
            log_event(
                _LOGGER,
                logging.WARNING,
                "document.import.physical_format.read.failed",
                "Word 段落首行缩进数值无效，相关物理事实标记为未知",
                module="document",
                component="import",
                fields={"stage": "explicit_first_line_indent"},
                error=exc,
            )
            features.explicit_first_line_indent_twips = None
