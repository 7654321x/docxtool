"""Shared structural readback for bound WPS snapshots, without host or disk I/O."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from io import BytesIO

from docx import Document

from . import native_format_plan as planner
from .native_blank_cleanup import (
    TitleBlankDeletion,
    remap_title_blank_source_indexes,
    verify_formatted_title_blank_projection,
)
from .native_format_plan import NativeFormatPlanError


@dataclass(frozen=True)
class NativeStructureExpectation:
    """Request-private snapshot of only the structural part of the Engine plan."""

    page_boxes: list | None
    formatted_sections: tuple
    planned_font_names: frozenset
    attachment_breaks: tuple[int, ...]
    spacing_rows: tuple[int, ...]
    source_layout_rows: tuple[int, ...]
    paragraph_decoration_rows: tuple[int, ...]
    font_decoration_rows: tuple[int, ...]
    retained_rows: tuple[int, ...]
    tables: tuple
    numbering: dict | None
    blank_deletions: tuple[TitleBlankDeletion, ...]
    preserve_section_layout: bool
    preserve_body_objects: bool
    preserved_styles: tuple
    normal_language: dict | None = None
    control_rows: tuple[int, ...] = ()
    preserved_story_sections: tuple = ()

    @property
    def requires_structure(self) -> bool:
        return bool(
            self.normal_language or self.page_boxes or self.formatted_sections or self.attachment_breaks
            or self.spacing_rows or self.source_layout_rows or self.retained_rows
            or self.tables or self.numbering or self.blank_deletions
            or self.preserve_section_layout or self.preserve_body_objects
        )


class NativeTitleBlankProjectionError(NativeFormatPlanError):
    """Preserve the Control route's existing public error mapping."""


def freeze_native_structure(plan: dict, *, preservation_records) -> NativeStructureExpectation:
    """Derive request-owned structural evidence from the planner, not the writer."""

    rows = plan["paragraphs"]
    preservation_records = tuple(preservation_records)
    page_boxes = deepcopy(plan.get("page_boxes"))
    sections = plan.get("sections", ())
    has_page_contract = bool(page_boxes or any(row.get("text_grid") for row in sections))
    preserve_layout = plan.get("preserve_section_layout") is True
    return NativeStructureExpectation(
        page_boxes=page_boxes,
        formatted_sections=tuple(deepcopy(sections)) if has_page_contract else (),
        planned_font_names=frozenset(planner.native_planned_font_names(plan)) if has_page_contract else frozenset(),
        attachment_breaks=tuple(row["source_index"] for row in rows if row.get("protected_attachment_page_break")),
        spacing_rows=tuple(row["source_index"] for row in rows if row.get("verify_contextual_spacing_off")),
        source_layout_rows=tuple(row["source_index"] for row in rows if row.get("verify_source_layout")),
        paragraph_decoration_rows=tuple(row["source_index"] for row in rows
                                        if row.get("decoration_cleanup", {}).get("paragraph")),
        font_decoration_rows=tuple(row["source_index"] for row in rows if row.get("decoration_cleanup", {}).get("font")),
        retained_rows=tuple(
            row["source_index"] for row in preservation_records
            if row.get("property_action") in {"preserve_inline_anchor", "preserve_leading_empty"}
        ),
        tables=tuple(deepcopy(plan.get("tables", ()))),
        numbering=deepcopy(plan.get("numbering")),
        blank_deletions=tuple(TitleBlankDeletion(**row) for row in plan.get("title_blank_deletions", ())),
        preserve_section_layout=preserve_layout,
        preserved_story_sections=tuple(deepcopy(sections)) if preserve_layout else (),
        preserve_body_objects=plan.get("preserve_body_objects") is True,
        preserved_styles=tuple(deepcopy(plan.get("styles", ()))) if preserve_layout else (),
        normal_language=deepcopy(plan.get("normal_language")),
        control_rows=tuple(row["source_index"] for row in preservation_records
                           if row.get("property_action") == "verify_break_positions"),
    )


def verify_native_structure(original_package: bytes, actual, expected: NativeStructureExpectation, *, observe=None):
    """Verify the actual snapshot against the same request-private package and plan.

    Projection can modify the verifier's private source tree; neither the
    archived source bytes nor the actual snapshot is rewritten. Preserve the
    identity of the numbering receipt and both parsed packages through checks.
    """

    def fact(name: str, **details) -> None:
        if observe is not None:
            observe(name, details)

    source = Document(BytesIO(original_package))
    if expected.normal_language:
        from .native_default_language import verify_and_project
        verify_and_project(source,actual,expected.normal_language)
    if expected.preserved_story_sections:
        if not expected.preserve_section_layout:
            raise NativeFormatPlanError("WPS_NATIVE_PLAN_SECTION_STRUCTURE_UNSUPPORTED")
        planner.project_verified_story_distances(source, expected.preserved_story_sections)
    breaks, spacing, source_layout = expected.attachment_breaks, expected.spacing_rows, expected.source_layout_rows
    blanks = expected.blank_deletions
    if expected.retained_rows:
        planner.verify_retained_rows(source, actual, expected.retained_rows, blanks)
        fact("inline_anchors", paragraph_count=len(expected.retained_rows))
    prefixes = planner.verify_numbering_receipt(source, actual, expected.numbering, blanks)
    if expected.numbering:
        fact("numbering", change_count=len(prefixes), paragraph_count=len(expected.numbering["held"]))
    if getattr(prefixes, "compaction_count", 0):
        fact("numbering_compaction", change_count=prefixes.compaction_count, property_group="numbering")
    if blanks:
        try:
            projected = verify_formatted_title_blank_projection(source, actual, blanks)
        except ValueError as exc:
            raise NativeTitleBlankProjectionError("WPS_NATIVE_PRESERVATION_MISMATCH") from exc
        # Keep the CT_Body object already cached by the python-docx Document.
        source._element.body[:] = list(projected)
        breaks, spacing, source_layout = (
            remap_title_blank_source_indexes(rows, blanks) for rows in (breaks, spacing, source_layout)
        )
        fact("title_blanks", change_count=len(blanks))
    if expected.normal_language:
        from .native_default_language import verify_body_languages
        verify_body_languages(source, actual, prefixes)
    materialization = {"materialized_numbering_prefixes": prefixes} if prefixes else {}
    if expected.control_rows:
        materialization["control_rows"] = frozenset(
            remap_title_blank_source_indexes(expected.control_rows, blanks) if blanks else expected.control_rows
        )
    separators = 0
    boxes = expected.page_boxes
    if boxes or expected.formatted_sections:
        separators = planner.verify_page_box_preservation(
            source, actual, boxes, formatted_sections=expected.formatted_sections,
            planned_font_names=expected.planned_font_names,
            **({"breaks": breaks} if breaks else {}),
            **({"tables": expected.tables} if expected.tables else {}),
            **materialization,
        )
    elif (breaks or expected.tables or expected.preserve_section_layout or expected.preserve_body_objects
          or blanks or expected.numbering or expected.retained_rows):
        aliases = []
        preserved_styles = expected.preserved_styles
        separators = planner.verify_protected_attachment_breaks(
            source, actual, breaks,
            **({"tables": expected.tables} if expected.tables else {}),
            **materialization,
            **({"preserve_section_layout": True} if expected.preserve_section_layout else {}),
            **({"preserve_body_objects": True} if (expected.preserve_body_objects or blanks
                                                   or expected.numbering or expected.retained_rows) else {}),
            **({"planned_styles": preserved_styles, "verified_aliases": aliases} if preserved_styles else {}),
        )
        if aliases:
            fact("footer_style_alias", property_action="verified_footer_style_alias", style_count=len(aliases))
    if separators:
        fact("empty_note_separators", separator_part_count=separators)
    planner.verify_contextual_spacing_off(actual, spacing)
    decoration_rows = {}
    for kind, rows in (("paragraph", expected.paragraph_decoration_rows), ("font", expected.font_decoration_rows)):
        for index in remap_title_blank_source_indexes(rows, blanks) if blanks else rows:
            decoration_rows.setdefault(index, set()).add(kind)
    planner.verify_source_paragraph_layout(source, actual, source_layout, decoration_rows=decoration_rows, observe=fact)
    if source_layout:
        fact("source_layout_preserved", paragraph_count=len(source_layout))
    if boxes and boxes[0].get("wps_number_in_dash"):
        fact("page_migration", property_action="verified_wps_page_migration", target_footer_count=len(boxes))
