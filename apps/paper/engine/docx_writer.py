from __future__ import annotations

import re
import os
import tempfile
import warnings
import zipfile
from copy import deepcopy
from pathlib import Path

from docx import Document as DocxDocument
from docx.enum.section import WD_ORIENT, WD_SECTION_START
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt
from docx.text.paragraph import Paragraph as DocxParagraph

from .docx_assets import copy_element_with_relationships, strip_comment_markers
from .footnotes import FootnoteManager, add_runs_with_footnotes, footnote_ids_in_text
from ..core.models import BreakAction, DocumentData, FormatConfig, LayoutPlan
from ..errors import PaperTemplateError
from ..infra.logging_utils import bind_log_context, log_event


ALIGN_MAP = {
    "左对齐": WD_ALIGN_PARAGRAPH.LEFT,
    "右对齐": WD_ALIGN_PARAGRAPH.RIGHT,
    "居中": WD_ALIGN_PARAGRAPH.CENTER,
    "两端对齐": WD_ALIGN_PARAGRAPH.JUSTIFY,
    "left": WD_ALIGN_PARAGRAPH.LEFT,
    "right": WD_ALIGN_PARAGRAPH.RIGHT,
    "center": WD_ALIGN_PARAGRAPH.CENTER,
    "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
}

FONT_SIZE_PT = {
    "初号": 42,
    "小初": 36,
    "一号": 26,
    "小一": 24,
    "二号": 22,
    "小二": 18,
    "三号": 16,
    "小三": 15,
    "四号": 14,
    "小四": 12,
    "五号": 10.5,
    "小五": 9,
    "六号": 7.5,
    "小六": 6.5,
    "七号": 5.5,
    "八号": 5,
}

PPR_ORDER = (
    "pStyle",
    "keepNext",
    "keepLines",
    "pageBreakBefore",
    "framePr",
    "widowControl",
    "numPr",
    "suppressLineNumbers",
    "pBdr",
    "shd",
    "tabs",
    "suppressAutoHyphens",
    "kinsoku",
    "wordWrap",
    "overflowPunct",
    "topLinePunct",
    "autoSpaceDE",
    "autoSpaceDN",
    "bidi",
    "adjustRightInd",
    "snapToGrid",
    "spacing",
    "ind",
    "contextualSpacing",
    "mirrorIndents",
    "suppressOverlap",
    "jc",
    "textDirection",
    "textAlignment",
    "outlineLvl",
    "divId",
    "rPr",
    "sectPr",
    "pPrChange",
)

RPR_ORDER = (
    "rStyle",
    "rFonts",
    "b",
    "i",
    "vanish",
    "color",
    "spacing",
    "w",
    "kern",
    "position",
    "sz",
    "szCs",
    "highlight",
    "u",
    "vertAlign",
)

STYLE_ORDER = (
    "name",
    "aliases",
    "basedOn",
    "next",
    "link",
    "autoRedefine",
    "hidden",
    "uiPriority",
    "semiHidden",
    "unhideWhenUsed",
    "qFormat",
    "locked",
    "personal",
    "personalCompose",
    "personalReply",
    "rsid",
    "pPr",
    "rPr",
    "tblPr",
    "trPr",
    "tcPr",
)

SECTPR_ORDER = (
    "headerReference",
    "footerReference",
    "endnotePr",
    "footnotePr",
    "type",
    "pgSz",
    "pgMar",
    "paperSrc",
    "pgBorders",
    "lnNumType",
    "pgNumType",
    "cols",
    "formProt",
    "vAlign",
    "noEndnote",
    "titlePg",
    "textDirection",
    "bidi",
    "rtlGutter",
    "docGrid",
    "sectPrChange",
)

SETTINGS_ORDER = (
    "writeProtection",
    "view",
    "zoom",
    "removePersonalInformation",
    "removeDateAndTime",
    "doNotDisplayPageBoundaries",
    "displayBackgroundShape",
    "printPostScriptOverText",
    "printFractionalCharacterWidth",
    "printFormsData",
    "embedTrueTypeFonts",
    "embedSystemFonts",
    "saveSubsetFonts",
    "saveFormsData",
    "mirrorMargins",
    "alignBordersAndEdges",
    "bordersDoNotSurroundHeader",
    "bordersDoNotSurroundFooter",
    "gutterAtTop",
    "hideSpellingErrors",
    "hideGrammaticalErrors",
    "activeWritingStyle",
    "proofState",
    "formsDesign",
    "attachedTemplate",
    "linkStyles",
    "stylePaneFormatFilter",
    "stylePaneSortMethod",
    "documentType",
    "mailMerge",
    "revisionView",
    "trackRevisions",
    "doNotTrackMoves",
    "doNotTrackFormatting",
    "documentProtection",
    "autoFormatOverride",
    "styleLockTheme",
    "styleLockQFSet",
    "defaultTabStop",
    "autoHyphenation",
    "consecutiveHyphenLimit",
    "hyphenationZone",
    "doNotHyphenateCaps",
    "showEnvelope",
    "summaryLength",
    "clickAndTypeStyle",
    "defaultTableStyle",
    "evenAndOddHeaders",
    "bookFoldRevPrinting",
    "bookFoldPrinting",
    "bookFoldPrintingSheets",
    "drawingGridHorizontalSpacing",
    "drawingGridVerticalSpacing",
    "displayHorizontalDrawingGridEvery",
    "displayVerticalDrawingGridEvery",
    "doNotUseMarginsForDrawingGridOrigin",
    "drawingGridHorizontalOrigin",
    "drawingGridVerticalOrigin",
    "doNotShadeFormData",
    "noPunctuationKerning",
    "characterSpacingControl",
    "printTwoOnOne",
    "strictFirstAndLastChars",
    "noLineBreaksAfter",
    "noLineBreaksBefore",
    "savePreviewPicture",
    "doNotValidateAgainstSchema",
    "saveInvalidXml",
    "ignoreMixedContent",
    "alwaysShowPlaceholderText",
    "doNotDemarcateInvalidXml",
    "saveXmlDataOnly",
    "useXSLTWhenSaving",
    "saveThroughXslt",
    "showXMLTags",
    "alwaysMergeEmptyNamespace",
    "updateFields",
    "hdrShapeDefaults",
    "footnotePr",
    "endnotePr",
    "compat",
    "docVars",
    "rsids",
    "mathPr",
    "uiCompat97To2003",
    "themeFontLang",
    "clrSchemeMapping",
    "doNotIncludeSubdocsInStats",
    "doNotAutoCompressPictures",
    "forceUpgrade",
    "captions",
    "readModeInkLockDown",
    "smartTagType",
    "schemaLibrary",
    "shapeDefaults",
    "doNotEmbedSmartTags",
    "decimalSymbol",
    "listSeparator",
)

NUMBERING_ORDER = (
    "numPicBullet",
    "abstractNum",
    "num",
    "numIdMacAtCleanup",
)

REFERENCE_NUMBER_TEXT_GAP = "    "
REFERENCE_TWO_DIGIT_NUMBER_TEXT_GAP = "   "

TOC_STYLE_NODES = (
    ("TOC1", "toc 1", "目录_一级标题"),
    ("TOC2", "toc 2", "目录_二级标题"),
    ("TOC3", "toc 3", "目录_三级标题"),
)

TOC_STYLE_BY_ID = {
    style_id: (f"toc{index}", node)
    for index, (style_id, _style_name, node) in enumerate(TOC_STYLE_NODES, start=1)
}


def _local_name(element_or_tag) -> str:
    tag = getattr(element_or_tag, "tag", element_or_tag)
    text = str(tag)
    if "}" in text:
        return text.rsplit("}", 1)[1]
    if ":" in text:
        return text.rsplit(":", 1)[1]
    return text


def _insert_ordered(parent, child, order: tuple[str, ...]) -> None:
    rank = {name: index for index, name in enumerate(order)}
    child_rank = rank.get(_local_name(child), len(order))
    for index, existing in enumerate(parent):
        if rank.get(_local_name(existing), len(order)) > child_rank:
            parent.insert(index, child)
            return
    parent.append(child)


def _set_unique_ordered(parent, tag: str, element, order: tuple[str, ...]) -> None:
    for existing in list(parent.findall(tag)):
        parent.remove(existing)
    _insert_ordered(parent, element, order)


def _sort_known_children(parent, order: tuple[str, ...]) -> None:
    children = list(parent)
    if len(children) < 2:
        return
    rank = {name: index for index, name in enumerate(order)}
    sorted_children = sorted(
        enumerate(children),
        key=lambda item: (rank.get(_local_name(item[1]), len(order)), item[0]),
    )
    if [child for _, child in sorted_children] == children:
        return
    for child in children:
        parent.remove(child)
    for _, child in sorted_children:
        parent.append(child)


def _dedupe_zip_entries(path: Path) -> bool:
    with zipfile.ZipFile(path, "r") as zin:
        infos = zin.infolist()
        if len(infos) == len({info.filename for info in infos}):
            return False

        entries: dict[str, tuple[zipfile.ZipInfo, bytes]] = {}
        order: list[str] = []
        for info in infos:
            data = zin.read(info.filename)
            if info.filename in entries:
                order.remove(info.filename)
            entries[info.filename] = (info, data)
            order.append(info.filename)

    handle, tmp_name = tempfile.mkstemp(suffix=".docx", dir=path.parent)
    os.close(handle)
    try:
        with zipfile.ZipFile(tmp_name, "w") as zout:
            for name in order:
                info, data = entries[name]
                new_info = zipfile.ZipInfo(filename=info.filename, date_time=info.date_time)
                new_info.compress_type = info.compress_type
                new_info.comment = info.comment
                new_info.extra = info.extra
                new_info.internal_attr = info.internal_attr
                new_info.external_attr = info.external_attr
                new_info.create_system = info.create_system
                zout.writestr(new_info, data)
        Path(tmp_name).replace(path)
        return True
    finally:
        Path(tmp_name).unlink(missing_ok=True)


def _save_docx_package(docx: DocxDocument, path: Path) -> bool:
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=r"Duplicate name: .*", category=UserWarning, module="zipfile")
        docx.save(path)
    return _dedupe_zip_entries(path)


def _rule_id(prefix: str, value: str | None = None) -> str:
    if not value:
        return prefix
    slug = re.sub(r"[^0-9a-zA-Z]+", "_", str(value)).strip("_").upper()
    return f"{prefix}_{slug}" if slug else prefix


def _twips(value) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except Exception:
        return None


def _number(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = re.search(r"-?\d+(?:\.\d+)?", str(value))
    return float(match.group(0)) if match else None


def _spacing_points(value) -> float | None:
    """Return an explicit point spacing value, preserving line-based defaults."""
    amount = _number(value)
    if amount is None or amount == 0:
        return None
    text = str(value).lower()
    if any(unit in text for unit in ("磅", "pt", "point")):
        return amount
    return None


def _spacing_length(value, *, char_pt: float = 12):
    """Return a physical spacing length when a template uses cm or pt units."""
    text = str(value or "").lower()
    if not any(unit in text for unit in ("cm", "厘米", "公分", "磅", "pt", "point")):
        return None
    return _length(value, char_pt=char_pt)


def _font_size_pt(value) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if text in FONT_SIZE_PT:
        return FONT_SIZE_PT[text]
    return _number(value)


def _line_spacing_spec(value) -> tuple[float, bool] | None:
    """Return ``(amount, is_multiple)`` using the template's explicit unit."""

    amount = _number(value)
    if amount is None:
        return None
    text = str(value or "").lower()
    point_value = any(unit in text for unit in ("磅", "pt", "point"))
    multiple_value = any(unit in text for unit in ("倍", "行", "line")) or (
        not point_value and amount < 5
    )
    return amount, multiple_value


def _length(value, *, char_pt: float = 12, default_unit: str = "pt"):
    amount = _number(value)
    if amount is None:
        return None
    text = str(value).lower()
    if any(unit in text for unit in ("字符", "字元", "char", "character")):
        return Pt(amount * char_pt)
    if any(unit in text for unit in ("cm", "厘米", "公分")):
        return Cm(amount)
    if any(unit in text for unit in ("行", "line")):
        return Pt(amount * char_pt)
    if any(unit in text for unit in ("磅", "pt", "point")):
        return Pt(amount)
    if default_unit == "line" or default_unit == "字符":
        return Pt(amount * char_pt)
    if default_unit == "cm":
        return Cm(amount)
    return Pt(amount)


def _physical_length(value):
    """Return a page-setting length without converting text or line units."""

    if isinstance(value, bool):
        raise PaperTemplateError("PAPER_TEMPLATE_PHYSICAL_LENGTH_INVALID")
    amount = _number(value)
    if amount is None:
        raise PaperTemplateError("PAPER_TEMPLATE_PHYSICAL_LENGTH_INVALID")
    text = str(value).strip().lower()
    if any(unit in text for unit in ("字符", "字元", "char", "character", "行", "line")):
        raise PaperTemplateError("PAPER_TEMPLATE_PHYSICAL_LENGTH_INVALID")
    if any(unit in text for unit in ("cm", "厘米", "公分")):
        return Cm(amount)
    if any(unit in text for unit in ("磅", "pt", "point")):
        return Pt(amount)
    if isinstance(value, (int, float)) or re.fullmatch(r"-?(?:\d+\.?\d*|\.\d+)", text):
        return Pt(amount)
    raise PaperTemplateError("PAPER_TEMPLATE_PHYSICAL_LENGTH_INVALID")


def _char_count(value, *, default_unit: str = "pt") -> float | None:
    amount = _number(value)
    if amount is None:
        return None
    text = str(value).lower()
    if any(unit in text for unit in ("字符", "字元", "char", "character")):
        return amount
    if any(unit in text for unit in ("cm", "厘米", "公分", "行", "line", "磅", "pt", "point")):
        return None
    if default_unit == "字符":
        return amount
    return None


def _set_reference_indent_element(ind, paragraph, *, char_pt: float) -> None:
    properties = paragraph.style.properties if paragraph.style else {}
    extra = paragraph.style.extra if paragraph.style else {}
    before_value = properties.get("text_indent_before") or properties.get("left_indent")
    hanging_value = extra.get("hanging_indent")
    before_chars = _char_count(before_value, default_unit="字符")
    hanging_chars = _char_count(hanging_value, default_unit="字符")
    before_length = None if before_chars is not None else _length(before_value, char_pt=char_pt, default_unit="字符")
    hanging_length = None if hanging_chars is not None else _length(hanging_value, char_pt=char_pt, default_unit="字符")

    if before_chars is not None:
        ind.set(qn("w:leftChars"), str(int(round(before_chars * 100))))
        ind.set(qn("w:left"), str(max(0, int(round(before_chars * char_pt * 20)))))
    elif before_length is not None:
        ind.set(qn("w:left"), str(max(0, int(round(before_length.twips)))))
        _clear_indent_attrs(ind, "w:leftChars")
    else:
        ind.set(qn("w:leftChars"), "0")
        ind.set(qn("w:left"), "0")

    if hanging_chars is not None:
        ind.set(qn("w:hangingChars"), str(int(round(hanging_chars * 100))))
        ind.set(qn("w:hanging"), str(max(0, int(round(hanging_chars * char_pt * 20)))))
    elif hanging_length is not None:
        ind.set(qn("w:hanging"), str(max(0, int(round(hanging_length.twips)))))
        _clear_indent_attrs(ind, "w:hangingChars")
    else:
        ind.set(qn("w:hangingChars"), "250")
        ind.set(qn("w:hanging"), str(max(0, int(round(2.5 * char_pt * 20)))))
    _clear_indent_attrs(ind, "w:firstLine", "w:firstLineChars")


def _set_reference_paragraph_indent(para, paragraph, *, char_pt: float) -> None:
    p_pr = para._p.get_or_add_pPr()
    ind = p_pr.get_or_add_ind()
    _set_reference_indent_element(ind, paragraph, char_pt=char_pt)
    _sort_known_children(p_pr, PPR_ORDER)


def _next_numbering_id(numbering, tag: str, attr: str) -> int:
    values: list[int] = []
    for element in numbering.findall(qn(tag)):
        value = element.get(qn(attr))
        if value is not None and str(value).isdigit():
            values.append(int(value))
    return (max(values) + 1) if values else 1


def _reference_level_text(format_text: object) -> str:
    text = str(format_text or "[{n}]").strip() or "[{n}]"
    if "{n}" in text:
        return text.replace("{n}", "%1")
    if "%1" in text:
        return text
    match = re.search(r"\d+", text)
    if match:
        return text[:match.start()] + "%1" + text[match.end():]
    return "[%1]"


def _append_reference_number_run_properties(level, paragraph, config: FormatConfig) -> None:
    properties = paragraph.style.properties if paragraph.style else {}
    font_name = config.global_settings.digit_font or config.global_settings.western_font or "Times New Roman"
    font_size = _font_size_pt(properties.get("font_size")) or 9
    size_value = str(int(round(font_size * 2)))

    r_pr = OxmlElement("w:rPr")
    r_fonts = OxmlElement("w:rFonts")
    for attr in ("w:ascii", "w:hAnsi", "w:cs"):
        r_fonts.set(qn(attr), str(font_name))
    _insert_ordered(r_pr, r_fonts, RPR_ORDER)

    size = OxmlElement("w:sz")
    size.set(qn("w:val"), size_value)
    _insert_ordered(r_pr, size, RPR_ORDER)

    complex_size = OxmlElement("w:szCs")
    complex_size.set(qn("w:val"), size_value)
    _insert_ordered(r_pr, complex_size, RPR_ORDER)
    _sort_known_children(r_pr, RPR_ORDER)
    level.append(r_pr)


def _create_reference_numbering(docx: DocxDocument, paragraph, config: FormatConfig) -> str:
    numbering = docx.part.numbering_part.element
    properties = paragraph.style.properties if paragraph.style else {}
    char_pt = _font_size_pt(properties.get("font_size")) or 9
    abstract_num_id = _next_numbering_id(numbering, "w:abstractNum", "w:abstractNumId")
    num_id = _next_numbering_id(numbering, "w:num", "w:numId")
    abstract_num = OxmlElement("w:abstractNum")
    abstract_num.set(qn("w:abstractNumId"), str(abstract_num_id))

    multi_level_type = OxmlElement("w:multiLevelType")
    multi_level_type.set(qn("w:val"), "singleLevel")
    abstract_num.append(multi_level_type)

    level = OxmlElement("w:lvl")
    level.set(qn("w:ilvl"), "0")
    start = OxmlElement("w:start")
    start.set(qn("w:val"), "1")
    level.append(start)
    num_fmt = OxmlElement("w:numFmt")
    num_fmt.set(qn("w:val"), "decimal")
    level.append(num_fmt)
    suffix = OxmlElement("w:suff")
    suffix.set(qn("w:val"), "nothing")
    level.append(suffix)
    level_text = OxmlElement("w:lvlText")
    level_text.set(qn("w:val"), _reference_level_text(paragraph.meta.get("numbering_format")))
    level.append(level_text)
    level_justification = OxmlElement("w:lvlJc")
    level_justification.set(qn("w:val"), "left")
    level.append(level_justification)

    p_pr = OxmlElement("w:pPr")
    ind = OxmlElement("w:ind")
    _set_reference_indent_element(ind, paragraph, char_pt=char_pt)
    p_pr.append(ind)
    level.append(p_pr)
    _append_reference_number_run_properties(level, paragraph, config)
    abstract_num.append(level)
    _insert_ordered(numbering, abstract_num, NUMBERING_ORDER)

    num = OxmlElement("w:num")
    num.set(qn("w:numId"), str(num_id))
    abstract_ref = OxmlElement("w:abstractNumId")
    abstract_ref.set(qn("w:val"), str(abstract_num_id))
    num.append(abstract_ref)
    _insert_ordered(numbering, num, NUMBERING_ORDER)
    return str(num_id)


def _apply_reference_auto_numbering(para, num_id: str) -> None:
    p_pr = para._p.get_or_add_pPr()
    num_pr = OxmlElement("w:numPr")
    level = OxmlElement("w:ilvl")
    level.set(qn("w:val"), "0")
    num_pr.append(level)
    numbering_id = OxmlElement("w:numId")
    numbering_id.set(qn("w:val"), str(num_id))
    num_pr.append(numbering_id)
    _set_unique_ordered(p_pr, qn("w:numPr"), num_pr, PPR_ORDER)
    _sort_known_children(p_pr, PPR_ORDER)


def _set_paragraph_spacing_lines(para, before_lines=None, after_lines=None) -> None:
    """Set paragraph space-before / space-after in lines.

    OOXML stores line-based spacing in *w:beforeLines* / *w:afterLines*
    as 100ths of a line.  This is the native "段前×行" / "段后×行"
    behaviour — NOT a point approximation.
    """
    if before_lines is None and after_lines is None:
        return
    pPr = para._p.get_or_add_pPr()
    spacing = pPr.find(qn("w:spacing"))
    if spacing is None:
        spacing = OxmlElement("w:spacing")
        _insert_ordered(pPr, spacing, PPR_ORDER)
    if before_lines is not None:
        for attr in ("w:before", "w:beforeAutospacing"):
            key = qn(attr)
            if key in spacing.attrib:
                del spacing.attrib[key]
        spacing.set(qn("w:beforeLines"), str(max(0, int(round(before_lines * 100)))))
    if after_lines is not None:
        for attr in ("w:after", "w:afterAutospacing"):
            key = qn(attr)
            if key in spacing.attrib:
                del spacing.attrib[key]
        spacing.set(qn("w:afterLines"), str(max(0, int(round(after_lines * 100)))))


def _set_paragraph_spacing_points(para, before_points=None, after_points=None) -> None:
    """Set explicit point spacing without overwriting the other paragraph side."""
    if before_points is None and after_points is None:
        return
    p_pr = para._p.get_or_add_pPr()
    spacing = _ensure_spacing_element(p_pr)
    if before_points is not None:
        for attr in ("w:beforeLines", "w:beforeAutospacing"):
            key = qn(attr)
            if key in spacing.attrib:
                del spacing.attrib[key]
        spacing.set(qn("w:before"), str(max(0, int(round(before_points * 20)))))
    if after_points is not None:
        for attr in ("w:afterLines", "w:afterAutospacing"):
            key = qn(attr)
            if key in spacing.attrib:
                del spacing.attrib[key]
        spacing.set(qn("w:after"), str(max(0, int(round(after_points * 20)))))


def _ensure_spacing_element(parent) -> OxmlElement:
    spacing = parent.find(qn("w:spacing"))
    if spacing is None:
        spacing = OxmlElement("w:spacing")
        _insert_ordered(parent, spacing, PPR_ORDER)
    return spacing


def _normalize_document_paragraph_defaults(docx: DocxDocument) -> None:
    styles_el = docx.styles.element
    doc_defaults = styles_el.find(qn("w:docDefaults"))
    if doc_defaults is not None:
        p_pr_default = doc_defaults.find(qn("w:pPrDefault"))
        if p_pr_default is None:
            p_pr_default = OxmlElement("w:pPrDefault")
            doc_defaults.append(p_pr_default)
        p_pr = p_pr_default.find(qn("w:pPr"))
        if p_pr is None:
            p_pr = OxmlElement("w:pPr")
            p_pr_default.append(p_pr)
        spacing = _ensure_spacing_element(p_pr)
        spacing.set(qn("w:before"), "0")
        spacing.set(qn("w:after"), "0")

    normal_style = None
    for style in styles_el.findall(qn("w:style")):
        if style.get(qn("w:styleId")) == "Normal":
            normal_style = style
            break
    if normal_style is not None:
        p_pr = normal_style.find(qn("w:pPr"))
        if p_pr is None:
            p_pr = OxmlElement("w:pPr")
            normal_style.append(p_pr)
        spacing = _ensure_spacing_element(p_pr)
        spacing.set(qn("w:before"), "0")
        spacing.set(qn("w:after"), "0")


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


def _run_font_snapshot(run) -> dict[str, object]:
    r_pr = run._element.rPr
    r_fonts = r_pr.rFonts if r_pr is not None else None
    return {
        "eastAsia": r_fonts.get(qn("w:eastAsia")) if r_fonts is not None else None,
        "ascii": r_fonts.get(qn("w:ascii")) if r_fonts is not None else None,
        "hAnsi": r_fonts.get(qn("w:hAnsi")) if r_fonts is not None else None,
        "complexScript": r_fonts.get(qn("w:cs")) if r_fonts is not None else None,
        "fontSizePt": run.font.size.pt if run.font.size is not None else None,
        "bold": run.font.bold,
    }


def _paragraph_format_snapshot(para) -> dict[str, object]:
    p_pr = para._p.get_or_add_pPr()
    spacing = p_pr.find(qn("w:spacing"))
    outline = p_pr.find(qn("w:outlineLvl"))
    ind = p_pr.find(qn("w:ind"))
    return {
        "alignment": str(para.alignment),
        "lineSpacingRule": str(para.paragraph_format.line_spacing_rule),
        "lineSpacing": str(para.paragraph_format.line_spacing),
        "beforeLines": spacing.get(qn("w:beforeLines")) if spacing is not None else None,
        "afterLines": spacing.get(qn("w:afterLines")) if spacing is not None else None,
        "leftIndent": _twips(para.paragraph_format.left_indent),
        "firstLineIndent": _twips(para.paragraph_format.first_line_indent),
        "leftChars": ind.get(qn("w:leftChars")) if ind is not None else None,
        "firstLineChars": ind.get(qn("w:firstLineChars")) if ind is not None else None,
        "hangingChars": ind.get(qn("w:hangingChars")) if ind is not None else None,
        "outlineLevel": outline.get(qn("w:val")) if outline is not None else None,
    }


def _clear_indent_attrs(ind, *attrs: str) -> None:
    for attr in attrs:
        key = qn(attr)
        if key in ind.attrib:
            del ind.attrib[key]


def _set_indent_chars(
    para,
    *,
    left_chars: float | None = None,
    first_line_chars: float | None = None,
    hanging_chars: float | None = None,
    char_pt: float = 12,
) -> None:
    p_pr = para._p.get_or_add_pPr()
    ind = p_pr.get_or_add_ind()
    _sort_known_children(p_pr, PPR_ORDER)
    if left_chars is not None:
        ind.set(qn("w:leftChars"), str(int(round(left_chars * 100))))
        ind.set(qn("w:left"), str(max(0, int(round(left_chars * char_pt * 20)))))
    if first_line_chars is not None:
        ind.set(qn("w:firstLineChars"), str(int(round(first_line_chars * 100))))
        ind.set(qn("w:firstLine"), str(max(0, int(round(first_line_chars * char_pt * 20)))))
        _clear_indent_attrs(ind, "w:hanging", "w:hangingChars")
    if hanging_chars is not None:
        ind.set(qn("w:hangingChars"), str(int(round(hanging_chars * 100))))
        ind.set(qn("w:hanging"), str(max(0, int(round(hanging_chars * char_pt * 20)))))
        _clear_indent_attrs(ind, "w:firstLine", "w:firstLineChars")


def _clear_indent_char_attrs(para, *attrs: str) -> None:
    p_pr = para._p.get_or_add_pPr()
    ind = p_pr.find(qn("w:ind"))
    if ind is None:
        return
    _clear_indent_attrs(ind, *attrs)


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
    num_restart.set(qn("w:val"), "eachPage")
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


def apply_run_fonts(run, paragraph, config: FormatConfig) -> None:
    before = _run_font_snapshot(run)
    r_pr = run._element.get_or_add_rPr()
    r_fonts = r_pr.get_or_add_rFonts()

    properties = paragraph.style.properties if paragraph.style else {}
    font = properties.get("font")
    if font:
        r_fonts.set(qn("w:eastAsia"), str(font))
        r_fonts.set(qn("w:hint"), "eastAsia")

    font_size = _font_size_pt(properties.get("font_size"))
    if font_size is not None:
        run.font.size = Pt(font_size)

    if "bold" in properties:
        run.font.bold = bool(properties["bold"])

    if paragraph.style and paragraph.style.node in config.global_settings.western_font_exceptions:
        log_event(
            "apply_run_fonts",
            paragraph_id=paragraph.id,
            paragraph_type=paragraph.type_id,
            text_preview=run.text,
            rule_id=_rule_id("WRITE_RUN_FONTS", paragraph.style.node),
            reason="node is configured to skip western font override",
            before=before,
            after=_run_font_snapshot(run),
            node=paragraph.style.node,
            east_asia_font=font,
            font_size=font_size,
            bold=properties.get("bold"),
            western_font_skipped=True,
            result="SKIP",
        )
        return

    western_font = config.global_settings.western_font
    digit_font = config.global_settings.digit_font or western_font
    ascii_font = digit_font or western_font
    h_ansi_font = western_font or digit_font
    if ascii_font:
        r_fonts.set(qn("w:ascii"), ascii_font)
    if h_ansi_font:
        r_fonts.set(qn("w:hAnsi"), h_ansi_font)
        r_fonts.set(qn("w:cs"), h_ansi_font)
    log_event(
        "apply_run_fonts",
        paragraph_id=paragraph.id,
        paragraph_type=paragraph.type_id,
        node=paragraph.style.node if paragraph.style else None,
        text_preview=run.text,
        rule_id=_rule_id("WRITE_RUN_FONTS", paragraph.style.node if paragraph.style else paragraph.type_id),
        reason="apply resolved East Asian and western font settings to run",
        before=before,
        after=_run_font_snapshot(run),
        east_asia_font=font,
        ascii_font=ascii_font,
        h_ansi_font=h_ansi_font,
        complex_script_font=h_ansi_font,
        font_size=font_size,
        bold=properties.get("bold"),
        result="OK",
    )


def _apply_line_spacing(para, value) -> None:
    spec = _line_spacing_spec(value)
    if spec is None:
        return
    amount, multiple_value = spec
    if multiple_value:
        para.paragraph_format.line_spacing_rule = WD_LINE_SPACING.MULTIPLE
        para.paragraph_format.line_spacing = amount
    else:
        para.paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        para.paragraph_format.line_spacing = Pt(amount)


def apply_paragraph_format(para, paragraph) -> None:
    properties = paragraph.style.properties if paragraph.style else {}
    extra = paragraph.style.extra if paragraph.style else {}
    before_snapshot = _paragraph_format_snapshot(para)
    alignment = properties.get("alignment")
    if alignment in ALIGN_MAP:
        para.alignment = ALIGN_MAP[alignment]

    _apply_line_spacing(para, properties.get("line_spacing"))

    # 段前 / 段后默认按「行」处理；模板明确写“磅”时保留点值语义。
    before_value = properties.get("space_before")
    after_value = properties.get("space_after")
    before_points = _spacing_points(before_value)
    after_points = _spacing_points(after_value)
    before_length = _spacing_length(before_value)
    after_length = _spacing_length(after_value)
    if before_length is not None:
        before_points = None
    if after_length is not None:
        after_points = None
    before_lines = None if before_points is not None else _number(before_value)
    after_lines = None if after_points is not None else _number(after_value)
    if before_length is not None:
        before_lines = None
    if after_length is not None:
        after_lines = None
    if before_lines is None and before_points is None:
        before_lines = 0
    if after_lines is None and after_points is None:
        after_lines = 0
    if before_length is None and after_length is None:
        _set_paragraph_spacing_lines(para, before_lines, after_lines)
        _set_paragraph_spacing_points(para, before_points, after_points)
    else:
        if before_length is not None:
            para.paragraph_format.space_before = before_length
        else:
            _set_paragraph_spacing_lines(para, before_lines, None)
            _set_paragraph_spacing_points(para, before_points, None)
        if after_length is not None:
            para.paragraph_format.space_after = after_length
        else:
            _set_paragraph_spacing_lines(para, None, after_lines)
            _set_paragraph_spacing_points(para, None, after_points)

    # 上方留空 / 下方留空 —— 同样是「行」
    blank_before_value = properties.get("blank_before")
    blank_after_value = properties.get("blank_after")
    blank_before_length = _spacing_length(blank_before_value)
    blank_after_length = _spacing_length(blank_after_value)
    blank_before = _number(blank_before_value)
    blank_after = _number(blank_after_value)
    if blank_before_length is not None:
        para.paragraph_format.space_before = blank_before_length
    if blank_after_length is not None:
        para.paragraph_format.space_after = blank_after_length
    if (blank_before is not None and blank_before_length is None) or (blank_after is not None and blank_after_length is None):
        _set_paragraph_spacing_lines(
            para,
            blank_before if blank_before is not None and blank_before_length is None else before_lines,
            blank_after if blank_after is not None and blank_after_length is None else after_lines,
        )

    char_pt = _font_size_pt(properties.get("font_size")) or 12

    # 左缩进 / 首行缩进 —— 默认以「字符」为单位
    left_indent_chars = _char_count(properties.get("left_indent"), default_unit="字符")
    first_line_indent_chars = _char_count(properties.get("first_line_indent"), default_unit="字符")
    left_indent = None if left_indent_chars is not None else _length(properties.get("left_indent"), char_pt=char_pt, default_unit="字符")
    first_line_indent = None if first_line_indent_chars is not None else _length(properties.get("first_line_indent"), char_pt=char_pt, default_unit="字符")
    if left_indent_chars is not None:
        _set_indent_chars(para, left_chars=left_indent_chars, char_pt=char_pt)
    elif left_indent is not None:
        para.paragraph_format.left_indent = left_indent
        _clear_indent_char_attrs(para, "w:leftChars")
    if first_line_indent_chars is not None:
        _set_indent_chars(para, first_line_chars=first_line_indent_chars, char_pt=char_pt)
    elif first_line_indent is not None:
        para.paragraph_format.first_line_indent = first_line_indent
        _clear_indent_char_attrs(para, "w:firstLineChars", "w:hangingChars")

    hanging_indent_chars = _char_count(extra.get("hanging_indent"), default_unit="字符")
    hanging_indent = None if hanging_indent_chars is not None else _length(extra.get("hanging_indent"), char_pt=char_pt, default_unit="字符")
    if hanging_indent_chars is not None:
        _set_indent_chars(para, left_chars=hanging_indent_chars, hanging_chars=hanging_indent_chars, char_pt=char_pt)
    elif hanging_indent is not None:
        para.paragraph_format.left_indent = hanging_indent
        para.paragraph_format.first_line_indent = -hanging_indent
        _clear_indent_char_attrs(para, "w:leftChars", "w:hangingChars", "w:firstLineChars")

    if paragraph.type_id == "references_entry":
        p_pr = para._p.get_or_add_pPr()
        _set_reference_paragraph_indent(para, paragraph, char_pt=char_pt)
        for tag in ("w:wordWrap", "w:autoSpaceDE", "w:autoSpaceDN"):
            for old in p_pr.findall(qn(tag)):
                p_pr.remove(old)
        word_wrap = OxmlElement("w:wordWrap")
        word_wrap.set(qn("w:val"), "0")
        _insert_ordered(p_pr, word_wrap, PPR_ORDER)
        for tag in ("w:autoSpaceDE", "w:autoSpaceDN"):
            element = OxmlElement(tag)
            element.set(qn("w:val"), "0")
            _insert_ordered(p_pr, element, PPR_ORDER)
        _sort_known_children(p_pr, PPR_ORDER)

    outline_level = properties.get("outline_level")
    if paragraph.type_id.startswith("heading") and "toc_outline_level" in paragraph.meta:
        outline_level = paragraph.meta.get("toc_outline_level")
    if paragraph.meta.get("toc_suppress_outline"):
        outline_level = None
        _clear_outline_level(para)
    else:
        _apply_outline_level(para, outline_level)

    if paragraph.type_id.startswith("toc") and paragraph.type_id != "toc":
        leader = WD_TAB_LEADER.DOTS if properties.get("leader", "点线") == "点线" else WD_TAB_LEADER.SPACES
        para.paragraph_format.tab_stops.add_tab_stop(Pt(450), WD_TAB_ALIGNMENT.RIGHT, leader)

    log_event(
        "apply_paragraph_format",
        paragraph_id=paragraph.id,
        paragraph_type=paragraph.type_id,
        text_preview=paragraph.text,
        rule_id=_rule_id("WRITE_PARAGRAPH_FORMAT", paragraph.style.node if paragraph.style else paragraph.type_id),
        reason="apply paragraph alignment, spacing, indent, and outline settings from style rule",
        before=before_snapshot,
        after=_paragraph_format_snapshot(para),
        node=paragraph.style.node if paragraph.style else None,
        alignment=alignment,
        line_spacing=properties.get("line_spacing"),
        space_before=properties.get("space_before"),
        space_after=properties.get("space_after"),
        blank_before=properties.get("blank_before"),
        blank_after=properties.get("blank_after"),
        left_indent=properties.get("left_indent"),
        first_line_indent=properties.get("first_line_indent"),
        hanging_indent=extra.get("hanging_indent"),
        outline_level=outline_level,
        applied_alignment=str(para.alignment),
        applied_space_before_lines=before_lines,
        applied_space_after_lines=after_lines,
        applied_left_indent=para.paragraph_format.left_indent,
        applied_first_line_indent=para.paragraph_format.first_line_indent,
        result="OK",
    )


def _apply_outline_level(para, value) -> None:
    level = _number(value)
    if level is None:
        return
    p_pr = para._p.get_or_add_pPr()
    outline = p_pr.find(qn("w:outlineLvl"))
    if outline is None:
        outline = OxmlElement("w:outlineLvl")
        _insert_ordered(p_pr, outline, PPR_ORDER)
    outline.set(qn("w:val"), str(max(int(level) - 1, 0)))


def _clear_outline_level(para) -> None:
    p_pr = para._p.get_or_add_pPr()
    for outline in list(p_pr.findall(qn("w:outlineLvl"))):
        p_pr.remove(outline)


def _set_unique(parent, tag, element):
    """Replace any existing child with *tag* with *element*."""
    _set_unique_ordered(parent, tag, element, PPR_ORDER)


def _disable_widow_control(para) -> None:
    """Set widowControl=0 on the paragraph to allow splitting across pages."""
    p_pr = para._p.get_or_add_pPr()
    wc = OxmlElement("w:widowControl")
    wc.set(qn("w:val"), "0")
    _set_unique_ordered(p_pr, qn("w:widowControl"), wc, PPR_ORDER)


def _append_body_element(docx, element) -> None:
    """Insert *element* before sectPr — the OOXML requirement that sectPr
    must be the last child of <w:body>."""
    body = docx.element.body
    sect_pr = body.sectPr
    if sect_pr is not None:
        sect_pr.addprevious(element)
    else:
        body.append(element)


def _last_body_content_element(docx):
    for element in reversed(list(docx.element.body)):
        if _local_name(element) != "sectPr":
            return element
    return None


def _element_has_page_break(element) -> bool:
    if element is None:
        return False
    return any(br.get(qn("w:type")) == "page" for br in element.iter(qn("w:br")))


def _element_has_section_break(element) -> bool:
    if element is None:
        return False
    return any(True for _ in element.iter(qn("w:sectPr")))


def _is_blank_page_break_paragraph(element) -> bool:
    if element is None or _local_name(element) != "p":
        return False
    if not _element_has_page_break(element) or _element_has_section_break(element):
        return False
    for node in element.iter():
        name = _local_name(node)
        if name in {"drawing", "pict", "object", "fldChar", "instrText"}:
            return False
        if name in {"t", "delText"} and (node.text or "").strip():
            return False
        if name == "br" and node.get(qn("w:type")) != "page":
            return False
    return True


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


def _append_original_paragraph_xml(docx, paragraph, config: FormatConfig) -> bool:
    original_xml = paragraph.meta.get("cover_original_xml")
    if paragraph.meta.get("asset_passthrough"):
        original_xml = paragraph.meta.get("original_xml")
    elif not paragraph.meta.get("render_passthrough") and paragraph.type_id != "passthrough":
        return False
    if original_xml is None:
        return False
    copied_xml = copy_element_with_relationships(
        original_xml,
        source_part=paragraph.meta.get("asset_source_part"),
        target_part=docx.part,
        strip_section_breaks=True,
    )
    if paragraph.meta.get("render_passthrough") and not paragraph.meta.get("asset_passthrough"):
        styled = DocxParagraph(copied_xml, docx)
        apply_paragraph_format(styled, paragraph)
        for run in styled.runs:
            apply_run_fonts(run, paragraph, config)
    comment_marker_count = strip_comment_markers(copied_xml)
    if (
        _is_blank_page_break_paragraph(copied_xml)
        and _is_blank_page_break_paragraph(_last_body_content_element(docx))
    ):
        log_event(
            "write_docx.passthrough",
            paragraph_id=paragraph.id,
            paragraph_type=paragraph.type_id,
            text_preview=paragraph.text,
            rule_id="WRITE_PASSTHROUGH_PARAGRAPH",
            reason="skip redundant consecutive blank page-break paragraph from source front matter",
            before={"hasOriginalXml": True},
            after={"xmlCopied": False},
            result="SKIP",
        )
        return True
    _append_body_element(docx, copied_xml)
    log_event(
        "write_docx.passthrough",
        paragraph_id=paragraph.id,
        paragraph_type=paragraph.type_id,
        text_preview=paragraph.text,
        rule_id="WRITE_PASSTHROUGH_PARAGRAPH",
        reason="reuse original paragraph XML without rebuilding formatting",
        before={"hasOriginalXml": True},
        after={"xmlCopied": True, "commentMarkersStripped": comment_marker_count},
        result="OK",
    )
    return True


def _handle_table_passthrough(docx, paragraph) -> bool:
    """If *paragraph* represents a table block, deepcopy its XML into the
    target document.  Preserves merged cells, borders, row heights,
    column widths — everything in the original <w:tbl> tree.

    Returns True if a table was handled, False otherwise.
    """
    table_xml = paragraph.meta.get("original_xml")
    if table_xml is None:
        return False

    # Detect whether the stored XML is a <w:tbl> element
    tag = getattr(table_xml, "tag", "")
    if not tag.endswith("}tbl"):
        return False

    copied_xml = copy_element_with_relationships(
        table_xml,
        source_part=paragraph.meta.get("asset_source_part"),
        target_part=docx.part,
    )
    comment_marker_count = strip_comment_markers(copied_xml)
    _append_body_element(docx, copied_xml)
    log_event(
        "table.passthrough",
        paragraph_id=paragraph.id,
        paragraph_type=paragraph.type_id,
        text_preview=paragraph.text,
        rule_id="WRITE_TABLE_PASSTHROUGH",
        reason="reuse original table XML to preserve merged cells and layout",
        before={"tag": tag},
        after={"xmlCopied": True, "commentMarkersStripped": comment_marker_count},
        result="OK",
    )
    return True


_BREAK_ACTION_START_MAP = {
    BreakAction.SECTION_NEXT_PAGE: WD_SECTION_START.NEW_PAGE,
    BreakAction.SECTION_CONTINUOUS: WD_SECTION_START.CONTINUOUS,
    BreakAction.SECTION_ODD_PAGE: WD_SECTION_START.ODD_PAGE,
    BreakAction.SECTION_EVEN_PAGE: WD_SECTION_START.EVEN_PAGE,
}


def _clear_paragraph(paragraph) -> None:
    element = paragraph._p
    for child in list(element):
        element.remove(child)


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
        section.different_first_page_header_footer = False
    else:
        section.different_first_page_header_footer = True
        _write_header_part(section.first_page_header, "", settings.header_odd_alignment, config)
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


def _field_instr_text(value: str):
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = value
    return instr


def _style_child(tag: str, value: object | None = None):
    element = OxmlElement(tag)
    if value is not None:
        element.set(qn("w:val"), str(value))
    return element


def _style_element(styles_el, style_id: str, name: str):
    style = None
    for candidate in styles_el.findall(qn("w:style")):
        if candidate.get(qn("w:styleId")) == style_id:
            style = candidate
            break
    if style is None:
        style = OxmlElement("w:style")
        styles_el.append(style)
    style.set(qn("w:type"), "paragraph")
    style.set(qn("w:styleId"), style_id)
    style.set(qn("w:customStyle"), "0")
    _set_unique_ordered(style, qn("w:name"), _style_child("w:name", name), STYLE_ORDER)
    _set_unique_ordered(style, qn("w:basedOn"), _style_child("w:basedOn", "Normal"), STYLE_ORDER)
    _set_unique_ordered(style, qn("w:next"), _style_child("w:next", "Normal"), STYLE_ORDER)
    _set_unique_ordered(style, qn("w:uiPriority"), _style_child("w:uiPriority", "39"), STYLE_ORDER)
    return style


def _style_spacing_from_rule(properties: dict) -> OxmlElement | None:
    spacing = OxmlElement("w:spacing")
    changed = False
    line_spacing_spec = _line_spacing_spec(properties.get("line_spacing"))
    if line_spacing_spec is not None:
        line_spacing, multiple_value = line_spacing_spec
        changed = True
        if multiple_value:
            spacing.set(qn("w:line"), str(max(0, int(round(line_spacing * 240)))))
            spacing.set(qn("w:lineRule"), "auto")
        else:
            spacing.set(qn("w:line"), str(max(0, int(round(line_spacing * 20)))))
            spacing.set(qn("w:lineRule"), "exact")
    before_lines = _number(properties.get("space_before"))
    after_lines = _number(properties.get("space_after"))
    if before_lines is not None:
        changed = True
        spacing.set(qn("w:beforeLines"), str(max(0, int(round(before_lines * 100)))))
    if after_lines is not None:
        changed = True
        spacing.set(qn("w:afterLines"), str(max(0, int(round(after_lines * 100)))))
    return spacing if changed else None


def _toc_tab_stop(properties: dict) -> OxmlElement:
    tab = OxmlElement("w:tab")
    tab.set(qn("w:val"), "right")
    tab.set(qn("w:leader"), "dot" if properties.get("leader", "点线") == "点线" else "none")
    tab.set(qn("w:pos"), str(450 * 20))
    return tab


def _style_paragraph_properties(rule, *, char_pt: float) -> OxmlElement:
    properties = rule.properties if rule else {}
    p_pr = OxmlElement("w:pPr")

    alignment = properties.get("alignment")
    if alignment in ALIGN_MAP:
        jc = OxmlElement("w:jc")
        jc.set(qn("w:val"), {
            WD_ALIGN_PARAGRAPH.LEFT: "left",
            WD_ALIGN_PARAGRAPH.RIGHT: "right",
            WD_ALIGN_PARAGRAPH.CENTER: "center",
            WD_ALIGN_PARAGRAPH.JUSTIFY: "both",
        }.get(ALIGN_MAP[alignment], "left"))
        _insert_ordered(p_pr, jc, PPR_ORDER)

    tabs = OxmlElement("w:tabs")
    tabs.append(_toc_tab_stop(properties))
    _insert_ordered(p_pr, tabs, PPR_ORDER)

    spacing = _style_spacing_from_rule(properties)
    if spacing is not None:
        _insert_ordered(p_pr, spacing, PPR_ORDER)

    left_indent_chars = _char_count(properties.get("left_indent"), default_unit="字符")
    left_indent = None if left_indent_chars is not None else _length(properties.get("left_indent"), char_pt=char_pt, default_unit="字符")
    if left_indent_chars is not None or left_indent is not None:
        ind = OxmlElement("w:ind")
        if left_indent_chars is not None:
            ind.set(qn("w:leftChars"), str(int(round(left_indent_chars * 100))))
            ind.set(qn("w:left"), str(max(0, int(round(left_indent_chars * char_pt * 20)))))
        elif left_indent is not None:
            ind.set(qn("w:left"), str(int(round(left_indent))))
        _insert_ordered(p_pr, ind, PPR_ORDER)

    _sort_known_children(p_pr, PPR_ORDER)
    return p_pr


def _style_run_properties(rule, config: FormatConfig) -> OxmlElement:
    properties = rule.properties if rule else {}
    r_pr = OxmlElement("w:rPr")
    font = properties.get("font")
    western_font = config.global_settings.western_font
    digit_font = config.global_settings.digit_font or western_font
    r_fonts = OxmlElement("w:rFonts")
    if font:
        r_fonts.set(qn("w:eastAsia"), str(font))
        r_fonts.set(qn("w:hint"), "eastAsia")
    if digit_font:
        r_fonts.set(qn("w:ascii"), str(digit_font))
    if western_font:
        r_fonts.set(qn("w:hAnsi"), str(western_font))
        r_fonts.set(qn("w:cs"), str(western_font))
    if r_fonts.attrib:
        _insert_ordered(r_pr, r_fonts, RPR_ORDER)

    font_size = _font_size_pt(properties.get("font_size"))
    if font_size is not None:
        size_value = str(int(round(font_size * 2)))
        size = OxmlElement("w:sz")
        size.set(qn("w:val"), size_value)
        _insert_ordered(r_pr, size, RPR_ORDER)
        complex_size = OxmlElement("w:szCs")
        complex_size.set(qn("w:val"), size_value)
        _insert_ordered(r_pr, complex_size, RPR_ORDER)

    if bool(properties.get("bold")):
        _insert_ordered(r_pr, OxmlElement("w:b"), RPR_ORDER)

    _sort_known_children(r_pr, RPR_ORDER)
    return r_pr


def _ensure_word_toc_styles(docx: DocxDocument, config: FormatConfig) -> None:
    styles_el = docx.styles.element
    for style_id, style_name, node in TOC_STYLE_NODES:
        rule = config.style_rules.get(node)
        char_pt = _font_size_pt(rule.properties.get("font_size")) if rule else None
        style = _style_element(styles_el, style_id, style_name)
        _set_unique_ordered(style, qn("w:pPr"), _style_paragraph_properties(rule, char_pt=char_pt or 12), STYLE_ORDER)
        _set_unique_ordered(style, qn("w:rPr"), _style_run_properties(rule, config), STYLE_ORDER)
        _sort_known_children(style, STYLE_ORDER)


def _toc_style_id(paragraph) -> str | None:
    p_pr = paragraph._p.pPr
    p_style = p_pr.find(qn("w:pStyle")) if p_pr is not None else None
    if p_style is not None:
        value = p_style.get(qn("w:val"))
        if value in TOC_STYLE_BY_ID:
            return value

    style = getattr(paragraph, "style", None)
    style_id = getattr(style, "style_id", None)
    if style_id in TOC_STYLE_BY_ID:
        return style_id

    style_name = (getattr(style, "name", "") or "").strip().lower().replace(" ", "")
    for candidate_id, (_type_id, _node) in TOC_STYLE_BY_ID.items():
        if style_name == candidate_id.lower():
            return candidate_id
    return None


def _apply_toc_paragraph_properties(paragraph, style_id: str, rule) -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    p_style = OxmlElement("w:pStyle")
    p_style.set(qn("w:val"), style_id)
    _set_unique_ordered(p_pr, qn("w:pStyle"), p_style, PPR_ORDER)

    char_pt = _font_size_pt(rule.properties.get("font_size")) if rule else None
    template_p_pr = _style_paragraph_properties(rule, char_pt=char_pt or 12)
    for child in list(template_p_pr):
        _set_unique_ordered(p_pr, child.tag, deepcopy(child), PPR_ORDER)
    _sort_known_children(p_pr, PPR_ORDER)


def _apply_toc_run_properties(paragraph, rule, config: FormatConfig) -> None:
    template_r_pr = _style_run_properties(rule, config)
    for run in paragraph.runs:
        r_pr = run._element.get_or_add_rPr()
        for child in list(template_r_pr):
            _set_unique_ordered(r_pr, child.tag, deepcopy(child), RPR_ORDER)
        _sort_known_children(r_pr, RPR_ORDER)


def apply_template_toc_styles_to_document(docx: DocxDocument, config: FormatConfig) -> DocxDocument:
    """Apply xlsx-driven TOC styles to style definitions and generated TOC paragraphs."""
    _ensure_word_toc_styles(docx, config)
    for paragraph in docx.paragraphs:
        style_id = _toc_style_id(paragraph)
        if not style_id:
            continue
        _type_id, node = TOC_STYLE_BY_ID[style_id]
        rule = config.style_rules.get(node)
        _apply_toc_paragraph_properties(paragraph, style_id, rule)
        _apply_toc_run_properties(paragraph, rule, config)
    return docx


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


def _normalize_openxml_child_order(docx: DocxDocument) -> None:
    for element in docx.element.iter():
        name = _local_name(element)
        if name == "pPr":
            _sort_known_children(element, PPR_ORDER)
        elif name == "sectPr":
            _sort_known_children(element, SECTPR_ORDER)
    _sort_known_children(docx.settings._element, SETTINGS_ORDER)


def _paragraph_text(paragraph) -> str:
    properties = paragraph.style.properties if paragraph.style else {}
    text = paragraph.text
    if paragraph.style and not text and paragraph.style.text:
        text = paragraph.style.text
    prefix_label = properties.get("prefix_label")
    if prefix_label and not text.startswith(str(prefix_label)):
        text = str(prefix_label) + text

    number_prefix = "" if paragraph.type_id == "references_entry" else paragraph.meta.get("number_prefix", "")
    if number_prefix:
        text = number_prefix + text
    return text


def _preserve_run_text_spaces(run) -> None:
    for text_element in run._element.findall(qn("w:t")):
        text_element.set(qn("xml:space"), "preserve")


def _paragraph_footnotes(doc: DocumentData, paragraph, text: str) -> dict[int, str]:
    footnotes = dict(paragraph.meta.get("footnotes") or {})
    for fn_id in footnote_ids_in_text(text):
        if fn_id not in footnotes and fn_id in doc.footnotes:
            footnotes[fn_id] = doc.footnotes[fn_id]
    return footnotes


def _reference_number_text_gap(paragraph) -> str:
    counter = paragraph.meta.get("counter")
    try:
        number = int(counter)
    except (TypeError, ValueError):
        return REFERENCE_NUMBER_TEXT_GAP
    return REFERENCE_TWO_DIGIT_NUMBER_TEXT_GAP if number >= 10 else REFERENCE_NUMBER_TEXT_GAP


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
        _normalize_document_paragraph_defaults(docx)
        _apply_section_settings(docx.sections[0], config)
        header_context = _header_context(doc)
        footnote_manager = FootnoteManager(config.style_rules.get("脚注"))
        triggered: set[str] = set()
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
                for step in layout.steps:
                    if step.start_node == node and node not in triggered:
                        triggered.add(node)
                        if not _apply_layout_after_existing_break(docx, step, config, header_context):
                            _apply_break_action(docx, step, config, header_context)
                        did_layout_break = True
                        break

            if (
                not did_layout_break
                and paragraph.style
                and paragraph.style.extra.get("auto_page_break")
                and node is not None
                and node not in triggered
                and len(docx.paragraphs) > 0
            ):
                triggered.add(node)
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
