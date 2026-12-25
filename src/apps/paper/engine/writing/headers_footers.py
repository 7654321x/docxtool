"""Paper DOCX writing: headers footers (canonical owner)."""

from __future__ import annotations

from ...core.models import DocumentData
from ...core.models import FormatConfig
from ...infra.logging_utils import log_event
from .constants import ALIGN_MAP, RPR_ORDER, SECTPR_ORDER, SETTINGS_ORDER
from docx import Document as DocxDocument
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docxtool.ooxml import insert_ordered as _insert_ordered
from docxtool.ooxml import set_unique_ordered as _set_unique_ordered
from docxtool.ooxml import sort_known_children as _sort_known_children
from .measurements import _font_size_pt as _font_size_pt
from .measurements import _number as _number
from .paragraph_primitives import _clear_paragraph
from .sections import _page_number_snapshot
import re

def _apply_page_number_run_style(run, config: FormatConfig) -> None:
    settings = config.global_settings
    font_name = settings.page_number_font or "Times New Roman"
    font_size = _font_size_pt(settings.page_number_font_size) or 9
    size_value = str(int(round(font_size * 2)))

    r_pr = run._element.get_or_add_rPr()
    r_fonts = OxmlElement("w:rFonts")
    for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        r_fonts.set(qn(attr), str(font_name))
    _set_unique_ordered(r_pr, qn("w:rFonts"), r_fonts, RPR_ORDER)

    size = OxmlElement("w:sz")
    size.set(qn("w:val"), size_value)
    _set_unique_ordered(r_pr, qn("w:sz"), size, RPR_ORDER)

    complex_size = OxmlElement("w:szCs")
    complex_size.set(qn("w:val"), size_value)
    _set_unique_ordered(r_pr, qn("w:szCs"), complex_size, RPR_ORDER)
    _sort_known_children(r_pr, RPR_ORDER)


def _add_page_number_footer(section, config: FormatConfig) -> None:
    section.footer.is_linked_to_previous = False
    paragraph = section.footer.paragraphs[0] if section.footer.paragraphs else section.footer.add_paragraph()
    _clear_paragraph(paragraph)
    paragraph.alignment = ALIGN_MAP.get(config.global_settings.page_number_alignment, WD_ALIGN_PARAGRAPH.CENTER)

    run = paragraph.add_run()
    _apply_page_number_run_style(run, config)
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = " PAGE "
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    run._r.append(begin)
    run._r.append(instr)
    run._r.append(end)


def _header_context(doc: DocumentData) -> dict[str, str]:
    """Resolve only the safe, template-defined values used by paper headers."""
    title = ""
    school = ""
    for paragraph in doc.paragraphs:
        text = str(paragraph.text or "").strip()
        if not text:
            continue
        if not title and paragraph.type_id == "title":
            title = text
        if not school and paragraph.meta.get("style_node") == "学校名称":
            school = text
        if title and school:
            break
    return {"title": title, "school": school}


def _resolve_header_text(value: object, context: dict[str, str]) -> str:
    text = str(value or "")
    for key, replacement in context.items():
        text = text.replace("{" + key + "}", replacement)
    return text.strip()


def _apply_header_run_style(run, config: FormatConfig) -> None:
    settings = config.global_settings
    font_name = settings.header_font or settings.western_font or "宋体"
    font_size = _font_size_pt(settings.header_font_size) or 9
    r_pr = run._element.get_or_add_rPr()
    r_fonts = OxmlElement("w:rFonts")
    for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        r_fonts.set(qn(attr), str(font_name))
    _set_unique_ordered(r_pr, qn("w:rFonts"), r_fonts, RPR_ORDER)
    size_value = str(int(round(font_size * 2)))
    size = OxmlElement("w:sz")
    size.set(qn("w:val"), size_value)
    _set_unique_ordered(r_pr, qn("w:sz"), size, RPR_ORDER)
    size_cs = OxmlElement("w:szCs")
    size_cs.set(qn("w:val"), size_value)
    _set_unique_ordered(r_pr, qn("w:szCs"), size_cs, RPR_ORDER)
    _sort_known_children(r_pr, RPR_ORDER)


def _write_header_part(part, text: str, alignment: str, config: FormatConfig) -> None:
    part.is_linked_to_previous = False
    paragraph = part.paragraphs[0] if part.paragraphs else part.add_paragraph()
    _clear_paragraph(paragraph)
    paragraph.alignment = ALIGN_MAP.get(alignment, WD_ALIGN_PARAGRAPH.LEFT)
    if text:
        run = paragraph.add_run(text)
        _apply_header_run_style(run, config)


def _apply_header_rule(
    docx: DocxDocument,
    section,
    rule: str,
    config: FormatConfig,
    context: dict[str, str],
) -> None:
    settings = config.global_settings
    if not settings.header_enabled or not rule or "不" in rule:
        return

    document_settings = docx.settings._element
    if settings.header_even_odd:
        even_odd = OxmlElement("w:evenAndOddHeaders")
        _set_unique_ordered(document_settings, qn("w:evenAndOddHeaders"), even_odd, SETTINGS_ORDER)
    section.header.is_linked_to_previous = False
    _write_header_part(
        section.header,
        _resolve_header_text(settings.header_odd_text, context),
        settings.header_odd_alignment,
        config,
    )
    if settings.header_even_odd:
        _write_header_part(
            section.even_page_header,
            _resolve_header_text(settings.header_even_text, context),
            settings.header_even_alignment,
            config,
        )
    if settings.header_first_page:
        # UI semantics are "首页不同": true maps directly to w:titlePg.
        section.different_first_page_header_footer = True
        _write_header_part(section.first_page_header, "", settings.header_odd_alignment, config)
    else:
        section.different_first_page_header_footer = False
    _sort_known_children(document_settings, SETTINGS_ORDER)
    log_event(
        "apply_header_rule",
        rule=rule,
        rule_id="WRITE_HEADER_RULE",
        reason="apply configured odd/even paper header at the body section boundary",
        header_enabled=settings.header_enabled,
        even_odd=settings.header_even_odd,
        first_page=settings.header_first_page,
        result="OK",
    )


def _clear_footer(section) -> None:
    section.footer.is_linked_to_previous = False
    for paragraph in section.footer.paragraphs:
        _clear_paragraph(paragraph)


def _page_number_rule(rule: str) -> dict[str, object]:
    text = (rule or "").strip()
    plan: dict[str, object] = {
        "show": bool(text),
        "continue_previous": False,
        "start": None,
        "format": None,
    }
    if not text:
        return plan
    if "不显示" in text:
        plan["show"] = False
        return plan
    if text.startswith("续前节") or "沿用" in text:
        plan["continue_previous"] = True
    if "正文页码" in text:
        plan["format"] = "decimal"
    elif "摘要页码" in text:
        plan["format"] = "upperRoman"
    if "大写罗马" in text:
        plan["format"] = "upperRoman"
    elif "小写罗马" in text:
        plan["format"] = "lowerRoman"
    elif "阿拉伯" in text:
        plan["format"] = "decimal"

    if text.startswith("起始"):
        plan["start"] = _number(text[2:]) or 1
    else:
        start_match = re.search(r"从\s*(\d+)\s*开始", text)
        if start_match:
            plan["start"] = int(start_match.group(1))
    return plan


def _apply_page_number_rule_to_section(
    section,
    rule: str,
    config: FormatConfig,
    *,
    preserve_existing_start: bool = False,
) -> None:
    """Configure page-number restart / continuation on a section."""
    plan = _page_number_rule(rule)
    before = _page_number_snapshot(section)
    if not rule:
        log_event(
            "apply_page_number_rule",
            rule=rule,
            rule_id="WRITE_PAGE_NUMBER_RULE",
            reason="empty page number rule leaves section footer numbering unchanged",
            before=before,
            after=before,
            plan=plan,
            result="SKIP",
        )
        return

    if not plan["show"]:
        _clear_footer(section)
    elif not plan["continue_previous"]:
        _add_page_number_footer(section, config)

    sect_pr = section._sectPr
    pg_num_type = sect_pr.find(qn("w:pgNumType"))

    if plan["start"] is not None or plan["format"] is not None:
        if pg_num_type is None:
            pg_num_type = OxmlElement("w:pgNumType")
            _insert_ordered(sect_pr, pg_num_type, SECTPR_ORDER)

    if plan["start"] is not None and pg_num_type is not None:
        pg_num_type.set(qn("w:start"), str(int(plan["start"])))
    elif plan["continue_previous"] and not preserve_existing_start:
        if pg_num_type is not None:
            try:
                del pg_num_type.attrib[qn("w:start")]
            except KeyError:
                pass

    if plan["format"] is not None and pg_num_type is not None:
        pg_num_type.set(qn("w:fmt"), str(plan["format"]))
    _sort_known_children(sect_pr, SECTPR_ORDER)
    log_event(
        "apply_page_number_rule",
        rule=rule,
        rule_id="WRITE_PAGE_NUMBER_RULE",
        reason="apply page-number display, restart, and numbering format to section footer",
        before=before,
        after=_page_number_snapshot(section),
        plan=plan,
        preserve_existing_start=preserve_existing_start,
        result="OK",
    )


def _apply_page_number_rule(section, rule: str, config: FormatConfig) -> None:
    _apply_page_number_rule_to_section(section, rule, config)
