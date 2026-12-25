"""Shared mutable state prepared once for a document export."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from docxtool.document.models import ParagraphData

from .body_continuations import coalesce_body_continuations_for_render
from .render_provenance import make_render_provenance, requires_native_anchor


@dataclass
class RenderContext:
    doc: Any
    section_relationship_parts: dict
    removed_external_relationships: list[dict]
    relationship_part_copier: Any
    referenced_style_copier: Any
    native_numbering_copier: Any
    section_part_copier: Any
    stats: dict
    page_rule: Any
    prev_was_title: bool
    prev_type_id: str
    body_flow_started: bool
    line_twips: int
    numbering_enabled: bool
    numbering_mode: str
    strict_preservation: bool
    normalization_processing: bool
    render_items: list
    paragraph_i: int
    deferred_body_log: list
    inline_heading_body_pairs: list
    section_paragraphs: list
    protected_paragraph_elements: set
    native_numbering_elements: set
    letterhead_detection: Any
    letterhead_enabled: bool
    preserve_input_letterhead: bool
    style_profile: str
    mixed_body_paragraph_elements: set = field(default_factory=set)
    source_scripts: dict = field(default_factory=dict)
    source_language_groups: list = field(default_factory=list)
    provenance: Any = None


def prepare_render_context(
    doc_data,
    rules,
    settings,
    output_path: str,
    numbering_options,
    letterhead_options,
    style_profile,
    *,
    compatibility_module,
) -> RenderContext:
    resolved_style_profile = compatibility_module._normalize_style_profile(
        style_profile
    )
    doc = compatibility_module.Document()
    compatibility_module.ensure_document_styles(
        doc,
        rules,
        settings,
        style_profile=resolved_style_profile,
    )
    section_relationship_parts = getattr(doc_data, "section_relationship_parts", {}) or {}
    removed_external_relationships: list[dict] = []
    relationship_part_copier = compatibility_module._SectionRelationshipCopier(
        doc.part.package,
        removed_external_relationships,
    )
    referenced_style_copier = compatibility_module._ReferencedStyleCopier(doc.styles.element)
    if resolved_style_profile == "wps_builtin":
        # Only native-WPS exports hide copied tool-specific isolation styles.
        referenced_style_copier._hide_managed_gallery = True
    native_numbering_copier = compatibility_module._NativeNumberingCopier(
        doc.part.numbering_part.element
    )
    section_part_copier = relationship_part_copier if section_relationship_parts else None
    stats = {
        "total": len(doc_data.paragraphs),
        "heading1": 0, "heading2": 0, "heading3": 0, "heading4": 0,
        "body": 0, "fallback_count": 0, "style_fallback_count": 0, "numpr_removed": 0,
        "output_path": output_path,
        "removed_external_relationships": removed_external_relationships,
        "inline_heading_body_verified": 0,
        "native_numbering_preserved": 0,
        "native_numbering_converted": 0,
    }
    page_rule = (
        rules[8]
        if len(rules) > 8
        else compatibility_module.StyleRule.default_for_row(8)
    )
    line_twips = compatibility_module._line_spacing_twips(settings)
    numbering_enabled = compatibility_module._feature_enabled(numbering_options, False)
    numbering_mode = str(
        compatibility_module._feature_options(numbering_options).get("mode", "safe")
        or "safe"
    ).lower()
    strict_preservation = bool(getattr(doc_data, "strict_preservation", False))
    normalization_processing = getattr(doc_data, "processing_strategy", "") == "normalize"
    format_scope = getattr(doc_data, "format_scope", None)
    if format_scope is not None:
        by_physical_index: dict[int, list] = {}
        for item in doc_data.paragraphs:
            features = getattr(item, "features", None)
            physical_index = getattr(features, "source_physical_paragraph_index", None)
            if physical_index is not None:
                by_physical_index.setdefault(physical_index, []).append(item)
        render_items = []
        selected = format_scope.source_physical_paragraph_indexes
        for source_block in doc_data.source_body_blocks:
            kind, physical_index, source = source_block[:3]
            if kind == "table":
                render_items.append(
                    ParagraphData("", "__table__", "", None, {"table": source})
                )
                continue
            candidates = by_physical_index.get(physical_index, [])
            editable = [
                item for item in candidates if not item.type_id.startswith("__")
            ]
            if physical_index in selected and editable:
                render_items.extend(editable)
                continue
            source_features = source_block[3]
            native_numbering = next(
                (
                    item.features.native_numbering
                    for item in editable
                    if item.features.native_numbering is not None
                ),
                source_features.native_numbering,
            )
            render_items.append(
                ParagraphData(
                    "",
                    "__preserved_source__",
                    "",
                    None,
                    {
                        "paragraph_xml": source,
                        "native_numbering": native_numbering,
                    },
                )
            )
    else:
        render_items = (
            list(doc_data.paragraphs)
            if strict_preservation
            else compatibility_module._normalize_signature_attachment_order(doc_data.paragraphs)
        )
        if not strict_preservation:
            render_items = coalesce_body_continuations_for_render(render_items)
    provenance = make_render_provenance(doc_data)
    if strict_preservation and provenance is not None and resolved_style_profile == "wps_builtin":
        # Keep opaque controls and bookmark boundaries intact. Plain manual
        # breaks have a separate, position-checked projection in the planner.
        anchors = {row[1]: row[2] for row in doc_data.source_body_blocks
                   if row[0] == "paragraph" and requires_native_anchor(row[2])}
        if anchors:
            render_items = [
                ParagraphData("", "__preserved_source__", "", item.features,
                              {"paragraph_xml": anchors[item.features.source_physical_paragraph_index]})
                if not item.type_id.startswith("__") and item.features is not None
                   and item.features.source_physical_paragraph_index in anchors else item
                for item in render_items
            ]
    if not strict_preservation and format_scope is None:
        compatibility_module._validate_signature_attachment_order(render_items)
    letterhead_detection = (
        getattr(doc_data, "letterhead_detection", None)
        or compatibility_module.LetterheadDetection()
    )
    letterhead_enabled = compatibility_module._feature_enabled(letterhead_options, False)
    return RenderContext(
        doc=doc,
        section_relationship_parts=section_relationship_parts,
        removed_external_relationships=removed_external_relationships,
        relationship_part_copier=relationship_part_copier,
        referenced_style_copier=referenced_style_copier,
        native_numbering_copier=native_numbering_copier,
        section_part_copier=section_part_copier,
        stats=stats,
        page_rule=page_rule,
        prev_was_title=False,
        prev_type_id="",
        body_flow_started=False,
        line_twips=line_twips,
        numbering_enabled=numbering_enabled,
        numbering_mode=numbering_mode,
        strict_preservation=strict_preservation,
        normalization_processing=normalization_processing,
        render_items=render_items,
        paragraph_i=0,
        deferred_body_log=[],
        inline_heading_body_pairs=[],
        section_paragraphs=[],
        protected_paragraph_elements=set(),
        native_numbering_elements=set(),
        letterhead_detection=letterhead_detection,
        letterhead_enabled=letterhead_enabled,
        preserve_input_letterhead=not letterhead_enabled,
        style_profile=resolved_style_profile,
        provenance=provenance,
    )
