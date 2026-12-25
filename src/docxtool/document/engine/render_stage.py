"""Canonical Official DOCX render stage: context preparation and paragraph output.

It owns only in-memory rendering and render diagnostics, not DOCX saving.
"""

from __future__ import annotations

import time

from docxtool.document.diagnostics import log_event


def execute_render_stage(
    doc_data, rules, settings, output_path,
    numbered_bold_enabled, numbering_options, letterhead_options,
    style_profile, *,
    compatibility_module, logger, source_id,
    prepare_render_context, render_document_items,
):
    render_started = time.monotonic()
    log_event(
        logger,
        20,
        "render.start",
        "开始渲染文档",
        module="engine",
        component="render",
        fields={
            "document_id": source_id,
            "paragraph_count": len(doc_data.paragraphs),
        },
    )
    try:
        context = prepare_render_context(
            doc_data,
            rules,
            settings,
            output_path,
            numbering_options,
            letterhead_options,
            style_profile,
            compatibility_module=compatibility_module,
        )
        render_document_items(
            context,
            doc_data,
            rules,
            settings,
            numbered_bold_enabled,
            compatibility_module=compatibility_module,
        )
    except Exception as exc:
        log_event(
            logger,
            40,
            "render.failed",
            "文档渲染失败",
            module="engine",
            component="render",
            fields={
                "document_id": source_id,
                "error_code": "DOCUMENT_RENDER_FAILED",
                "error_type": type(exc).__name__,
                "duration_ms": int((time.monotonic() - render_started) * 1000),
            },
            error=exc,
        )
        raise
    rendered_doc = getattr(context, "doc", None)
    section_count = len(getattr(rendered_doc, "sections", ()))
    log_event(
        logger,
        20,
        "render.complete",
        "文档渲染完成",
        module="engine",
        component="render",
        fields={
            "document_id": source_id,
            "paragraph_count": len(doc_data.paragraphs),
            "section_count": section_count,
            "duration_ms": int((time.monotonic() - render_started) * 1000),
        },
    )

    return context
