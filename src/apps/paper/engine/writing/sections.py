"""Paper DOCX writing: sections (canonical owner)."""

from __future__ import annotations

from ...core.models import FormatConfig
from ...infra.logging_utils import log_event
from .constants import SECTPR_ORDER
from docx.enum.section import WD_ORIENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm
from docxtool.ooxml import set_unique_ordered as _set_unique_ordered
from docxtool.ooxml import sort_known_children as _sort_known_children
from .measurements import _physical_length as _physical_length
from .measurements import _twips as _twips

def _page_dimensions(page_size: str, orientation: str):
    if str(page_size).strip().upper() != "A4":
        raise ValueError("PAPER_PAGE_SIZE_UNSUPPORTED")
    width, height = Cm(21), Cm(29.7)
    orientation_value = str(orientation).strip().lower()
    if orientation_value in {"横向", "landscape"}:
        return height, width, WD_ORIENT.LANDSCAPE
    if orientation_value in {"纵向", "portrait"}:
        return width, height, WD_ORIENT.PORTRAIT
    raise ValueError("PAPER_ORIENTATION_UNSUPPORTED")


def _section_snapshot(section) -> dict[str, object]:
    return {
        "orientation": str(section.orientation),
        "pageWidth": _twips(section.page_width),
        "pageHeight": _twips(section.page_height),
        "topMargin": _twips(section.top_margin),
        "bottomMargin": _twips(section.bottom_margin),
        "leftMargin": _twips(section.left_margin),
        "rightMargin": _twips(section.right_margin),
        "headerDistance": _twips(section.header_distance),
        "footerDistance": _twips(section.footer_distance),
    }


def _page_number_snapshot(section) -> dict[str, object]:
    sect_pr = section._sectPr
    pg_num_type = sect_pr.find(qn("w:pgNumType"))
    footnote_pr = sect_pr.find(qn("w:footnotePr"))
    footnote_restart = footnote_pr.find(qn("w:numRestart")) if footnote_pr is not None else None
    footnote_start = footnote_pr.find(qn("w:numStart")) if footnote_pr is not None else None
    return {
        "footerLinkedToPrevious": section.footer.is_linked_to_previous,
        "start": pg_num_type.get(qn("w:start")) if pg_num_type is not None else None,
        "format": pg_num_type.get(qn("w:fmt")) if pg_num_type is not None else None,
        "hasPageNumberFooter": "PAGE" in section.footer._element.xml,
        "footnoteRestart": footnote_restart.get(qn("w:val")) if footnote_restart is not None else None,
        "footnoteStart": footnote_start.get(qn("w:val")) if footnote_start is not None else None,
    }


def _apply_section_footnote_policy(section) -> None:
    sect_pr = section._sectPr
    footnote_pr = OxmlElement("w:footnotePr")
    num_fmt = OxmlElement("w:numFmt")
    num_fmt.set(qn("w:val"), "decimal")
    footnote_pr.append(num_fmt)
    num_start = OxmlElement("w:numStart")
    num_start.set(qn("w:val"), "1")
    footnote_pr.append(num_start)
    num_restart = OxmlElement("w:numRestart")
    num_restart.set(qn("w:val"), "continuous")
    footnote_pr.append(num_restart)
    _set_unique_ordered(sect_pr, qn("w:footnotePr"), footnote_pr, SECTPR_ORDER)
    _sort_known_children(sect_pr, SECTPR_ORDER)


def _apply_section_settings(section, config: FormatConfig) -> None:
    settings = config.global_settings
    before = _section_snapshot(section)
    width, height, orientation = _page_dimensions(settings.page_size, settings.orientation)
    section.orientation = orientation
    section.page_width = width
    section.page_height = height

    for attr, value in [
        ("top_margin", settings.margin_top),
        ("bottom_margin", settings.margin_bottom),
        ("left_margin", settings.margin_left),
        ("right_margin", settings.margin_right),
        ("header_distance", settings.header_distance),
        ("footer_distance", settings.footer_distance),
    ]:
        setattr(section, attr, _physical_length(value))
    _apply_section_footnote_policy(section)
    log_event(
        "apply_section_settings",
        rule_id="WRITE_SECTION_SETTINGS",
        reason="apply global page size, orientation, and margins to section",
        before=before,
        after=_section_snapshot(section),
        page_size=settings.page_size,
        orientation=settings.orientation,
        header_distance=settings.header_distance,
        footer_distance=settings.footer_distance,
        result="OK",
    )
