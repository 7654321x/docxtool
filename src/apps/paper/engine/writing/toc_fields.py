"""TOC field XML generation and hidden TC marker mechanics for Paper."""

from __future__ import annotations

from docx import Document as DocxDocument
from docx.enum.text import WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

from docxtool.ooxml import set_unique_ordered as _set_unique_ordered
from ...core.models import FormatConfig
from .constants import RPR_ORDER, SETTINGS_ORDER
from .measurements import _number
from .toc_styles import apply_template_toc_styles_to_document

def _field_instr_text(value: str):
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = value
    return instr



def _word_toc_max_depth(config: FormatConfig) -> int:
    """Use the template's actual outline contract for the generated Word TOC."""
    levels: list[int] = []
    for rule in config.heading_rules:
        if not rule.include_in_toc:
            continue
        level = rule.toc_level if rule.toc_level is not None else rule.level
        if isinstance(level, int) and level > 0:
            levels.append(level)
    return max(levels, default=3)


def _add_word_toc_field(docx: DocxDocument, config: FormatConfig, max_depth: int | None = None) -> None:
    if max_depth is None:
        max_depth = _word_toc_max_depth(config)
    apply_template_toc_styles_to_document(docx, config)
    paragraph = docx.add_paragraph()

    paragraph.paragraph_format.tab_stops.add_tab_stop(Pt(450), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
    run_begin = paragraph.add_run()
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    run_begin._element.append(fld_begin)

    run_instr = paragraph.add_run()
    run_instr._element.append(_field_instr_text(f' TOC \\o "1-{max_depth}" \\h \\z \\u \\f '))

    run_sep = paragraph.add_run()
    fld_sep = OxmlElement("w:fldChar")
    fld_sep.set(qn("w:fldCharType"), "separate")
    run_sep._element.append(fld_sep)

    placeholder = paragraph.add_run("请在 Word 中更新目录")
    placeholder._element.get_or_add_rPr()

    run_end = paragraph.add_run()
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run_end._element.append(fld_end)

    settings = docx.settings
    update_fields = OxmlElement("w:updateFields")
    update_fields.set(qn("w:val"), "true")
    _set_unique_ordered(settings._element, qn("w:updateFields"), update_fields, SETTINGS_ORDER)


def _escape_field_text(value: object) -> str:
    return str(value).replace("\\", "\\\\").replace('"', r"\"")


def _append_hidden_tc_field(para, paragraph) -> None:
    text = paragraph.meta.get("toc_tc_text")
    if not text:
        return
    level = int(_number(paragraph.meta.get("toc_tc_level")) or 1)
    run = para.add_run()
    r_pr = run._element.get_or_add_rPr()
    vanish = OxmlElement("w:vanish")
    _set_unique_ordered(r_pr, qn("w:vanish"), vanish, RPR_ORDER)
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run._element.append(fld_begin)
    run._element.append(_field_instr_text(f' TC "{_escape_field_text(text)}" \\l {level} '))
    run._element.append(fld_end)
