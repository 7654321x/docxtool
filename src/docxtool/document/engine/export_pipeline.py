"""Compatibility facade for original Engine exporter.

The canonical rendering/export coordination lives in document.exporting.pipeline.
Keep prepare/render/finalize patchable via this module and core._export_pipeline.
"""

from __future__ import annotations

from .export_finalize import finalize_export
from .paragraph_renderer import render_document_items
from .render_context import prepare_render_context

from ..exporting.pipeline import run_export


def export_doc(doc_data, rules, settings, output_path,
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
               _compatibility_module=None):
    """Retain original signature and runtime monkeypatch compatibility."""
    return run_export(
        doc_data, rules, settings, output_path,
        numbered_bold_enabled, page_number_enabled,
        numbering_options, page_number_options,
        signature_block_options, table_format_options,
        cleanup_options, letterhead_options,
        style_profile=style_profile,
        chinese_line_break_options=chinese_line_break_options,
        _compatibility_module=_compatibility_module,
        prepare_render_context_callback=prepare_render_context,
        render_document_items_callback=render_document_items,
        finalize_export_callback=finalize_export,
    )
