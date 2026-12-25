"""Canonical whole-document rendering and final export sequencing."""

from __future__ import annotations

import hashlib
import time

from docxtool.document.diagnostics import log_event

from .finalize import finalize_export as _default_finalize_export
from ..engine.paragraph_renderer import render_document_items as _default_render_document_items
from ..engine.render_context import prepare_render_context as _default_prepare_render_context
from ..engine.render_stage import execute_render_stage


def run_export(doc_data, rules, settings, output_path,
               numbered_bold_enabled=True,
               page_number_enabled=True,
               numbering_options=None,
               page_number_options=None,
               signature_block_options=None,
               table_format_options=None,
               cleanup_options=None,
               letterhead_options=None,
               *,
               style_profile="docxtool",
               chinese_line_break_options=None,
               _compatibility_module=None,
               prepare_render_context_callback=None,
               render_document_items_callback=None,
               finalize_export_callback=None):
    """Prepare, render, finalize, and return the unchanged export statistics."""
    if _compatibility_module is None:
        from docxtool.document.engine import core as _compatibility_module

    prepare_render_context = (
        _default_prepare_render_context if prepare_render_context_callback is None
        else prepare_render_context_callback
    )
    render_document_items = (
        _default_render_document_items if render_document_items_callback is None
        else render_document_items_callback
    )
    finalize_export = (
        _default_finalize_export if finalize_export_callback is None
        else finalize_export_callback
    )

    logger = _compatibility_module.logger
    source_id = hashlib.sha256(str(doc_data.filepath).encode("utf-8")).hexdigest()[:12]
    context = execute_render_stage(
        doc_data, rules, settings, output_path,
        numbered_bold_enabled, numbering_options, letterhead_options,
        style_profile,
        compatibility_module=_compatibility_module,
        logger=logger,
        source_id=source_id,
        prepare_render_context=prepare_render_context,
        render_document_items=render_document_items,
    )

    export_started = time.monotonic()
    log_event(
        logger,
        20,
        "export.start",
        "开始导出 DOCX",
        module="exporter",
        component="pipeline",
        fields={"document_id": source_id},
    )
    try:
        stats = finalize_export(
            context,
            doc_data,
            rules,
            settings,
            output_path,
            page_number_enabled,
            page_number_options,
            signature_block_options,
            table_format_options,
            cleanup_options,
            letterhead_options,
            compatibility_module=_compatibility_module,
            chinese_line_break_options=chinese_line_break_options,
        )
    except Exception as exc:
        log_event(
            logger,
            40,
            "export.failed",
            "DOCX 导出失败",
            module="exporter",
            component="pipeline",
            fields={
                "document_id": source_id,
                "error_code": "DOCUMENT_EXPORT_FAILED",
                "error_type": type(exc).__name__,
                "duration_ms": int((time.monotonic() - export_started) * 1000),
            },
            error=exc,
        )
        raise
    exported_doc = getattr(context, "doc", None)
    provenance = getattr(context, "provenance", None)
    if provenance is not None:
        from ..engine.render_provenance import RENDERED_PACKAGE_DIGEST, SOURCE_PACKAGE_DIGEST, TRACE_KEY, package_digest

        stats[TRACE_KEY] = provenance.finish(exported_doc)
        stats[SOURCE_PACKAGE_DIGEST] = provenance.source_digest
        stats[RENDERED_PACKAGE_DIGEST] = package_digest(output_path)
    section_count = len(getattr(exported_doc, "sections", ()))
    log_event(
        logger,
        20,
        "export.complete",
        "DOCX 导出完成",
        module="exporter",
        component="pipeline",
        fields={
            "document_id": source_id,
            "section_count": section_count,
            "duration_ms": int((time.monotonic() - export_started) * 1000),
            "warning_count": len(stats.get("compatibility_warnings", []) or [])
            if isinstance(stats, dict)
            else 0,
        },
    )
    return stats
