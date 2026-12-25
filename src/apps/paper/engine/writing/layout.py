"""Paper DOCX writing: layout (canonical owner)."""

from __future__ import annotations

from ...core.models import BreakAction
from ...core.models import FormatConfig
from ...infra.logging_utils import log_event
from .body import _element_has_page_break, _element_has_section_break, _last_body_content_element
from docx import Document as DocxDocument
from docx.enum.section import WD_SECTION_START
from .headers_footers import _apply_header_rule, _apply_page_number_rule, _apply_page_number_rule_to_section
from .paragraph_primitives import _rule_id
from .sections import _apply_section_settings

_BREAK_ACTION_START_MAP = {
    BreakAction.SECTION_NEXT_PAGE: WD_SECTION_START.NEW_PAGE,
    BreakAction.SECTION_CONTINUOUS: WD_SECTION_START.CONTINUOUS,
    BreakAction.SECTION_ODD_PAGE: WD_SECTION_START.ODD_PAGE,
    BreakAction.SECTION_EVEN_PAGE: WD_SECTION_START.EVEN_PAGE,
}


def _apply_layout_after_existing_break(
    docx: DocxDocument,
    step,
    config: FormatConfig,
    header_context: dict[str, str],
) -> bool:
    if step.break_action == BreakAction.NONE:
        return False

    last_element = _last_body_content_element(docx)
    has_page_break = _element_has_page_break(last_element)
    has_section_break = _element_has_section_break(last_element)
    if not has_page_break and not has_section_break:
        return False

    before = {"paragraphCount": len(docx.paragraphs), "sectionCount": len(docx.sections)}
    if step.break_action == BreakAction.PAGE_BREAK:
        if step.page_number_rule:
            _apply_page_number_rule_to_section(
                docx.sections[-1],
                step.page_number_rule,
                config,
                preserve_existing_start=True,
            )
        log_event(
            "apply_break_action",
            rule_id=_rule_id("WRITE_BREAK_ACTION", step.start_node),
            reason="layout break skipped because preserved pre-front XML already ends with a Word page/section break; page-number rule applied to current section",
            before=before,
            after={"paragraphCount": len(docx.paragraphs), "sectionCount": len(docx.sections)},
            module=step.module,
            start_node=step.start_node,
            break_action=step.break_action.value,
            page_number_rule=step.page_number_rule,
            result="OK",
        )
        return True

    if step.break_action in _BREAK_ACTION_START_MAP:
        if has_section_break and len(docx.sections) > 0:
            section = docx.sections[-1]
        else:
            section = docx.add_section(WD_SECTION_START.CONTINUOUS)
        _apply_section_settings(section, config)
        _apply_page_number_rule(section, step.page_number_rule, config)
        _apply_header_rule(docx, section, step.header_rule, config, header_context)
        log_event(
            "apply_break_action",
            rule_id=_rule_id("WRITE_BREAK_ACTION", step.start_node),
            reason="existing preserved page/section break is reused; continuous section applies template numbering without adding another page",
            before=before,
            after={"paragraphCount": len(docx.paragraphs), "sectionCount": len(docx.sections)},
            module=step.module,
            start_node=step.start_node,
            break_action=step.break_action.value,
            page_number_rule=step.page_number_rule,
            result="OK",
        )
        return True

    return False


def _apply_layout_step_to_current_context(
    docx: DocxDocument,
    step,
    config: FormatConfig,
    header_context: dict[str, str],
) -> None:
    """Apply a layout step's section-level settings to the active section."""
    section = docx.sections[-1]
    _apply_section_settings(section, config)
    _apply_page_number_rule_to_section(section, step.page_number_rule, config)
    _apply_header_rule(docx, section, step.header_rule, config, header_context)


def _apply_break_action(
    docx: DocxDocument,
    step,
    config: FormatConfig,
    header_context: dict[str, str],
) -> None:
    """Execute a layout step's break action on the document."""
    before = {"paragraphCount": len(docx.paragraphs), "sectionCount": len(docx.sections)}
    if step.break_action == BreakAction.NONE:
        log_event(
            "apply_break_action",
            rule_id=_rule_id("WRITE_BREAK_ACTION", step.start_node),
            reason="layout step requires no explicit break action",
            before=before,
            after=before,
            module=step.module,
            start_node=step.start_node,
            break_action=step.break_action.value,
            page_number_rule=step.page_number_rule,
            result="SKIP",
        )
        return

    if step.break_action == BreakAction.PAGE_BREAK:
        docx.add_page_break()
        if step.page_number_rule:
            _apply_page_number_rule_to_section(
                docx.sections[-1],
                step.page_number_rule,
                config,
                preserve_existing_start=True,
            )
        log_event(
            "apply_break_action",
            rule_id=_rule_id("WRITE_BREAK_ACTION", step.start_node),
            reason="layout step inserts a page break before the first matching node and applies page-number rule to current section",
            before=before,
            after={"paragraphCount": len(docx.paragraphs), "sectionCount": len(docx.sections)},
            module=step.module,
            start_node=step.start_node,
            break_action=step.break_action.value,
            page_number_rule=step.page_number_rule,
            result="OK",
        )
        return

    start_type = _BREAK_ACTION_START_MAP.get(step.break_action)
    if start_type is None:
        log_event(
            "apply_break_action",
            rule_id=_rule_id("WRITE_BREAK_ACTION", step.start_node),
            reason="break action has no mapped Word section start type",
            before=before,
            after=before,
            module=step.module,
            start_node=step.start_node,
            break_action=step.break_action.value,
            page_number_rule=step.page_number_rule,
            result="SKIP",
        )
        return

    # Section breaks require at least one paragraph in the document.
    # If none exist yet the default section already covers it, but it still
    # needs the configured page-number rule for front matter such as abstracts.
    if len(docx.paragraphs) == 0:
        _apply_layout_step_to_current_context(docx, step, config, header_context)
        log_event(
            "apply_break_action",
            rule_id=_rule_id("WRITE_BREAK_ACTION", step.start_node),
            reason="section break skipped because document has no paragraphs yet; layout settings applied to default section",
            before=before,
            after={"paragraphCount": len(docx.paragraphs), "sectionCount": len(docx.sections)},
            module=step.module,
            start_node=step.start_node,
            break_action=step.break_action.value,
            page_number_rule=step.page_number_rule,
            result="OK",
        )
        return

    new_section = docx.add_section(start_type)
    _apply_section_settings(new_section, config)
    _apply_page_number_rule_to_section(new_section, step.page_number_rule, config)
    _apply_header_rule(docx, new_section, step.header_rule, config, header_context)
    log_event(
        "apply_break_action",
        rule_id=_rule_id("WRITE_BREAK_ACTION", step.start_node),
        reason="layout step inserts a new section and applies section settings",
        before=before,
        after={"paragraphCount": len(docx.paragraphs), "sectionCount": len(docx.sections)},
        module=step.module,
        start_node=step.start_node,
        break_action=step.break_action.value,
        page_number_rule=step.page_number_rule,
        result="OK",
    )
