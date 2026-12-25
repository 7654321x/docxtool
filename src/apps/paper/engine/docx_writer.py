from __future__ import annotations

import warnings
from pathlib import Path

from docx import Document as DocxDocument
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from docxtool.ooxml import (
    local_name as _local_name,
    sort_known_children as _sort_known_children,
)
from docxtool.ooxml_package import (
    dedupe_zip_entries as _dedupe_zip_entries,
    preserve_source_note_parts,
    preserve_source_section_headers,
    sanitize_disallowed_chart_external_relationships as _sanitize_package_chart_relationships,
)

from .footnotes import FootnoteManager, add_runs_with_footnotes
from ..core.models import DocumentData, FormatConfig, LayoutPlan
from ..infra.logging_utils import bind_log_context, log_event

# Compat facade: implementation owners live under writing/; callers keep old symbols.
from .writing.paragraph_primitives import (
    _rule_id as _rule_id,
    _set_paragraph_spacing_lines as _set_paragraph_spacing_lines,
    _set_paragraph_spacing_points as _set_paragraph_spacing_points,
    _ensure_spacing_element as _ensure_spacing_element,
    _normalize_document_paragraph_defaults as _normalize_document_paragraph_defaults,
    _run_font_snapshot as _run_font_snapshot,
    _paragraph_format_snapshot as _paragraph_format_snapshot,
    _clear_indent_attrs as _clear_indent_attrs,
    _set_indent_chars as _set_indent_chars,
    _clear_indent_char_attrs as _clear_indent_char_attrs,
    _apply_line_spacing as _apply_line_spacing,
    _apply_outline_level as _apply_outline_level,
    _clear_outline_level as _clear_outline_level,
    _set_unique as _set_unique,
    _disable_widow_control as _disable_widow_control,
    _clear_paragraph as _clear_paragraph,
    _paragraph_text as _paragraph_text,
    _preserve_run_text_spaces as _preserve_run_text_spaces,
    _paragraph_footnotes as _paragraph_footnotes,
    _reference_number_text_gap as _reference_number_text_gap,
)
from .writing.references import (
    _set_reference_indent_element as _set_reference_indent_element,
    _set_reference_paragraph_indent as _set_reference_paragraph_indent,
    _next_numbering_id as _next_numbering_id,
    _reference_level_text as _reference_level_text,
    _append_reference_number_run_properties as _append_reference_number_run_properties,
    _create_reference_numbering as _create_reference_numbering,
    _apply_reference_auto_numbering as _apply_reference_auto_numbering,
)
from .writing.paragraphs import (
    apply_run_fonts as apply_run_fonts,
    apply_paragraph_format as apply_paragraph_format,
)
from .writing.sections import (
    _page_dimensions as _page_dimensions,
    _section_snapshot as _section_snapshot,
    _page_number_snapshot as _page_number_snapshot,
    _apply_section_footnote_policy as _apply_section_footnote_policy,
    _apply_section_settings as _apply_section_settings,
)
from .writing.headers_footers import (
    _apply_page_number_run_style as _apply_page_number_run_style,
    _add_page_number_footer as _add_page_number_footer,
    _header_context as _header_context,
    _resolve_header_text as _resolve_header_text,
    _apply_header_run_style as _apply_header_run_style,
    _write_header_part as _write_header_part,
    _apply_header_rule as _apply_header_rule,
    _clear_footer as _clear_footer,
    _page_number_rule as _page_number_rule,
    _apply_page_number_rule_to_section as _apply_page_number_rule_to_section,
    _apply_page_number_rule as _apply_page_number_rule,
)
from .writing.body import (
    _append_body_element as _append_body_element,
    _last_body_content_element as _last_body_content_element,
    _element_has_page_break as _element_has_page_break,
    _element_has_section_break as _element_has_section_break,
    _is_blank_page_break_paragraph as _is_blank_page_break_paragraph,
    _append_original_paragraph_xml as _append_original_paragraph_xml,
    _handle_table_passthrough as _handle_table_passthrough,
)
from .writing.layout import (
    _apply_layout_after_existing_break as _apply_layout_after_existing_break,
    _apply_layout_step_to_current_context as _apply_layout_step_to_current_context,
    _apply_break_action as _apply_break_action,
)

# Backwards-compatible names are explicitly re-exported from the writing capability.
# Compatibility facade: canonical Paper Writer constants live in writing.constants.
from .writing.constants import (
    ALIGN_MAP as ALIGN_MAP,
    FONT_SIZE_PT as FONT_SIZE_PT,
    PPR_ORDER as PPR_ORDER,
    RPR_ORDER as RPR_ORDER,
    STYLE_ORDER as STYLE_ORDER,
    SECTPR_ORDER as SECTPR_ORDER,
    SETTINGS_ORDER as SETTINGS_ORDER,
    NUMBERING_ORDER as NUMBERING_ORDER,
    REFERENCE_NUMBER_TEXT_GAP as REFERENCE_NUMBER_TEXT_GAP,
    REFERENCE_TWO_DIGIT_NUMBER_TEXT_GAP as REFERENCE_TWO_DIGIT_NUMBER_TEXT_GAP,
    TOC_TITLE_STYLE as TOC_TITLE_STYLE,
    TOC_STYLE_NODES as TOC_STYLE_NODES,
    TOC_STYLE_BY_ID as TOC_STYLE_BY_ID,
    TOC_STYLE_DEFINITIONS as TOC_STYLE_DEFINITIONS,
)

# Compatibility facade: mechanical Paper template measurements live in writing.measurements.
from .writing.measurements import (
    _twips as _twips,
    _number as _number,
    _spacing_points as _spacing_points,
    _spacing_length as _spacing_length,
    _spacing_lines as _spacing_lines,
    _font_size_pt as _font_size_pt,
    _line_spacing_spec as _line_spacing_spec,
    _length as _length,
    _physical_length as _physical_length,
    _char_count as _char_count,
)

# Compatibility facade: TOC contract values are owned by writing.toc_contract.
from .writing.toc_contract import (
    _toc_alignment_name as _toc_alignment_name,
    _toc_length_points as _toc_length_points,
    _resolved_toc_rule as _resolved_toc_rule,
    _toc_rule_contract as _toc_rule_contract,
    build_toc_format_contract as build_toc_format_contract,
)

# Compatibility facade: TOC OOXML styles are implemented in writing.toc_styles.
from .writing.toc_styles import (
    _style_child as _style_child,
    _style_element as _style_element,
    _style_spacing_from_rule as _style_spacing_from_rule,
    _toc_tab_stop as _toc_tab_stop,
    _style_paragraph_properties as _style_paragraph_properties,
    _style_run_properties as _style_run_properties,
    _ensure_word_toc_styles as _ensure_word_toc_styles,
    _toc_style_id as _toc_style_id,
    _apply_toc_paragraph_properties as _apply_toc_paragraph_properties,
    _apply_toc_run_properties as _apply_toc_run_properties,
    apply_template_toc_styles_to_document as apply_template_toc_styles_to_document,
)

# Compatibility facade: Word TOC field mechanics live in writing.toc_fields.
from .writing.toc_fields import (
    _field_instr_text as _field_instr_text,
    _word_toc_max_depth as _word_toc_max_depth,
    _add_word_toc_field as _add_word_toc_field,
    _escape_field_text as _escape_field_text,
    _append_hidden_tc_field as _append_hidden_tc_field,
)




# Compatibility facades: canonical ZIP/relationship mechanics live in docxtool.ooxml_package.
def _sanitize_disallowed_chart_external_relationships(path: Path) -> int:
    return _sanitize_package_chart_relationships(path, on_sanitize=log_event)


def _save_docx_package(docx: DocxDocument, path: Path) -> bool:
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=r"Duplicate name: .*", category=UserWarning, module="zipfile")
        docx.save(path)
    deduped = _dedupe_zip_entries(path)
    _sanitize_disallowed_chart_external_relationships(path)
    return deduped


































































































def _resolve_toc_style_config(config_or_path: FormatConfig | str | Path) -> FormatConfig:
    if isinstance(config_or_path, FormatConfig):
        return config_or_path
    from .config_loader import load_xlsx_config

    return load_xlsx_config(config_or_path)


def apply_template_toc_styles(path: str | Path, config_or_path: FormatConfig | str | Path) -> Path:
    """Re-apply template TOC formatting to a DOCX file after Word field updates."""
    docx_path = Path(path)
    config = _resolve_toc_style_config(config_or_path)
    docx = DocxDocument(str(docx_path))
    apply_template_toc_styles_to_document(docx, config)
    _normalize_openxml_child_order(docx)
    _save_docx_package(docx, docx_path)
    return docx_path
















def _normalize_openxml_child_order(docx: DocxDocument) -> None:
    for element in docx.element.iter():
        name = _local_name(element)
        if name == "pPr":
            _sort_known_children(element, PPR_ORDER)
        elif name == "sectPr":
            _sort_known_children(element, SECTPR_ORDER)
    _sort_known_children(docx.settings._element, SETTINGS_ORDER)










def write_docx(
    doc: DocumentData,
    layout: LayoutPlan,
    config: FormatConfig,
    output_path: str | Path,
) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with bind_log_context(stage="write", engine="WriteEngine", module="DocxWriter"):
        log_event(
            "write_docx.start",
            output_path=path,
            paragraph_count=len(doc.paragraphs),
            layout_steps=len(layout.steps),
            result="OK",
        )
        docx = DocxDocument()
        if doc.meta.get("math_count") and config.global_settings.formula_font:
            # Preserve OMML runs, fractions and explicit styles. Only change
            # the document default used for math without its own override.
            settings = docx.settings.element
            math_pr = settings.find(qn("m:mathPr"))
            if math_pr is None:
                math_pr = OxmlElement("m:mathPr")
                settings.append(math_pr)
            math_font = math_pr.find(qn("m:mathFont"))
            if math_font is None:
                math_font = OxmlElement("m:mathFont")
                math_pr.insert(0, math_font)
            math_font.set(qn("m:val"), config.global_settings.formula_font)
        _normalize_document_paragraph_defaults(docx)
        _apply_section_settings(docx.sections[0], config)
        header_context = _header_context(doc)
        footnote_manager = FootnoteManager(config.style_rules.get("脚注"))
        triggered_flow_steps: set[int] = set()
        triggered_auto_page_break_nodes: set[str] = set()
        reference_num_id: str | None = None
        reference_entries_written = False

        for paragraph in doc.paragraphs:
            node = paragraph.style.node if paragraph.style else None
            paragraph_before = {
                "paragraphCount": len(docx.paragraphs),
                "sectionCount": len(docx.sections),
            }
            log_event(
                "write_docx.paragraph",
                paragraph_id=paragraph.id,
                paragraph_type=paragraph.type_id,
                node=node,
                text_preview=paragraph.text,
                has_style=paragraph.style is not None,
                before=paragraph_before,
                result="OK",
            )
            did_layout_break = False
            if node is not None:
                for step_index, step in enumerate(layout.steps):
                    if step_index in triggered_flow_steps:
                        continue
                    if node == step.start_node or node in step.alternate_start_nodes:
                        triggered_flow_steps.add(step_index)
                        if not _apply_layout_after_existing_break(docx, step, config, header_context):
                            _apply_break_action(docx, step, config, header_context)
                        did_layout_break = True
                        break

            if (
                not did_layout_break
                and paragraph.style
                and paragraph.style.extra.get("auto_page_break")
                and node is not None
                and node not in triggered_auto_page_break_nodes
                and len(docx.paragraphs) > 0
            ):
                triggered_auto_page_break_nodes.add(node)
                before_break = {"paragraphCount": len(docx.paragraphs), "sectionCount": len(docx.sections)}
                docx.add_page_break()
                log_event(
                    "write_docx.auto_page_break",
                    paragraph_id=paragraph.id,
                    paragraph_type=paragraph.type_id,
                    text_preview=paragraph.text,
                    rule_id=_rule_id("WRITE_AUTO_PAGE_BREAK", node),
                    reason="style extra requests an automatic page break before first occurrence of node",
                    before=before_break,
                    after={"paragraphCount": len(docx.paragraphs), "sectionCount": len(docx.sections)},
                    result="OK",
                )

            if _append_original_paragraph_xml(docx, paragraph, config):
                continue

            if _handle_table_passthrough(docx, paragraph):
                continue

            if paragraph.meta.get("toc_field"):
                before_toc = {"paragraphCount": len(docx.paragraphs)}
                _add_word_toc_field(docx, config)
                log_event(
                    "write_docx.word_toc_field",
                    paragraph_id=paragraph.id,
                    paragraph_type=paragraph.type_id,
                    text_preview=paragraph.text,
                    rule_id="WRITE_TOC_FIELD",
                    reason="visible Word TOC field lets Word generate real page numbers after field update",
                    before=before_toc,
                    after={"paragraphCount": len(docx.paragraphs)},
                    result="OK",
                )
                continue

            text = _paragraph_text(paragraph)
            para = docx.add_paragraph()
            if paragraph.type_id == "references_entry":
                text = _reference_number_text_gap(paragraph) + text.lstrip()
                run = para.add_run(text)
                _preserve_run_text_spaces(run)
            else:
                add_runs_with_footnotes(para, text, _paragraph_footnotes(doc, paragraph, text), footnote_manager)
            _append_hidden_tc_field(para, paragraph)
            apply_paragraph_format(para, paragraph)
            if paragraph.type_id == "references_entry":
                if (
                    reference_num_id is None
                    or (reference_entries_written and paragraph.meta.get("counter") == 1)
                ):
                    reference_num_id = _create_reference_numbering(docx, paragraph, config)
                reference_entries_written = True
                _apply_reference_auto_numbering(para, reference_num_id)
            _disable_widow_control(para)
            for run in para.runs:
                apply_run_fonts(run, paragraph, config)
            log_event(
                "write_docx.paragraph.done",
                paragraph_id=paragraph.id,
                paragraph_type=paragraph.type_id,
                text_preview=text,
                rule_id=_rule_id("WRITE_PARAGRAPH", node or paragraph.type_id),
                reason="paragraph content is written with resolved text, formatting, and fonts",
                before=paragraph_before,
                after={"paragraphCount": len(docx.paragraphs), "sectionCount": len(docx.sections)},
                result="OK",
            )

        footnote_manager.apply_references()
        footnote_manager.build_footnotes_part(docx)
        # Preserve source note OPC parts for copied paragraphs with existing
        # footnote/endnote references. If generated/source notes conflict,
        # refuse silent note loss instead of overwriting their IDs.
        source_path = doc.meta.get("source_path") if isinstance(doc.meta, dict) else None
        if source_path and Path(source_path).is_file():
            preserve_source_note_parts(source_path, docx)
            preserve_source_section_headers(source_path, docx)
        _normalize_openxml_child_order(docx)
        deduped_zip_entries = _save_docx_package(docx, path)
        log_event(
            "write_docx.saved",
            output_path=path,
            paragraphs_written=len(docx.paragraphs),
            deduped_zip_entries=deduped_zip_entries,
            result="OK",
        )
        return path
