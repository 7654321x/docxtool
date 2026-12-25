"""Structural paragraph style catalog for generated DOCX files."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from docxtool.document.configuration.models import PageSettings, StyleRule, line_spacing_to_twips
from docxtool.document.engine.paragraph_styles import (
    STYLE_PROFILE_DOCXTOOL,
    STYLE_PROFILE_WPS_BUILTIN,
    normalize_style_profile,
)
from docxtool.document.errors import ExportError
from docxtool.document.letterhead_config import MARK_FONT_SIZE_PT, default_letterhead_config


@dataclass(frozen=True)
class _ParagraphStyleSpec:
    style_id: str
    name: str
    rule_index: int
    alignment: str | None = None
    first_line_indent: float | None = None
    keep_with_next: bool = False
    outline_level: int | None = None


_SIGN_DATE = _ParagraphStyleSpec("DCT-Date", "Docxtool Date", 23)
_WPS_DATE_LINE = _ParagraphStyleSpec("DCT-DateLine", "Docxtool Date Line", 11)

_STYLE_SPECS: tuple[_ParagraphStyleSpec, ...] = (
    _ParagraphStyleSpec("DCT-Title", "Docxtool Title", 0, keep_with_next=True),
    _ParagraphStyleSpec("DCT-DocumentNumber", "Docxtool Document Number", 5, "居中", 0.0),
    _ParagraphStyleSpec("DCT-Author", "Docxtool Author", 12),
    _ParagraphStyleSpec("DCT-RoleName", "Docxtool Role Name", 13),
    _ParagraphStyleSpec("DCT-Recipient", "Docxtool Recipient", 10, outline_level=9),
    _ParagraphStyleSpec("DCT-Heading1", "Docxtool Heading 1", 1, outline_level=0),
    _ParagraphStyleSpec("DCT-Heading2", "Docxtool Heading 2", 2, outline_level=1),
    _ParagraphStyleSpec("DCT-Heading3", "Docxtool Heading 3", 3, outline_level=2),
    _ParagraphStyleSpec("DCT-Heading4", "Docxtool Heading 4", 4, outline_level=3),
    _ParagraphStyleSpec("DCT-Body", "Docxtool Body", 5),
    _ParagraphStyleSpec("DCT-Responsibility", "Docxtool Responsibility", 5, "左对齐", 0.0),
    _ParagraphStyleSpec("DCT-Signature", "Docxtool Signature", 22),
    _SIGN_DATE,
    _ParagraphStyleSpec("DCT-AttachmentNote", "Docxtool Attachment Note", 17),
    _ParagraphStyleSpec("DCT-AttachmentNoteItem", "Docxtool Attachment Note Item", 18),
    _ParagraphStyleSpec("DCT-AttachmentMark", "Docxtool Attachment Mark", 19, keep_with_next=True),
    _ParagraphStyleSpec("DCT-AttachmentTitle", "Docxtool Attachment Title", 20, keep_with_next=True),
    _ParagraphStyleSpec("DCT-AttachmentBody", "Docxtool Attachment Body", 21),
)

LETTERHEAD_MARK_FONT_SIZE_PT = MARK_FONT_SIZE_PT  # Compatibility name; templates can override.

_LETTERHEAD_STYLE_SPECS: tuple[_ParagraphStyleSpec, ...] = (
    _ParagraphStyleSpec("DCT-LetterheadSpacer", "Docxtool Letterhead Spacer", 5, "左对齐", 0.0),
    _ParagraphStyleSpec("DCT-LetterheadMark", "Docxtool Letterhead Mark", 0, "居中", 0.0),
    _ParagraphStyleSpec("DCT-DocumentNumber", "Docxtool Document Number", 5, "居中", 0.0),
    _ParagraphStyleSpec("DCT-SignerLine", "Docxtool Signer Line", 5, "左对齐", 0.0),
    _ParagraphStyleSpec("DCT-LetterheadSeparator", "Docxtool Letterhead Separator", 5, "左对齐", 0.0),
)

_WPS_BUILTIN_STYLE_SPECS: tuple[_ParagraphStyleSpec, ...] = (
    _ParagraphStyleSpec("Normal", "Normal", 5),
    _ParagraphStyleSpec("Heading1", "heading 1", 1, outline_level=0),
    _ParagraphStyleSpec("Heading2", "heading 2", 2, outline_level=1),
    _ParagraphStyleSpec("Heading3", "heading 3", 3, outline_level=2),
    _ParagraphStyleSpec("Heading4", "heading 4", 4, outline_level=3),
)

_ALIGNMENT_TO_JC = {
    "左对齐": "left",
    "居中": "center",
    "右对齐": "right",
    "两端对齐": "both",
}


def scoped_wps_date_style_id(source_styles) -> str:
    """A local selection cannot install a new shared style in an older file."""
    if _WPS_DATE_LINE.name not in source_styles and _SIGN_DATE.name in source_styles:
        return _SIGN_DATE.style_id
    return _WPS_DATE_LINE.style_id


def is_catalog_custom_paragraph_style(style_id: str, name: str) -> bool:
    """Recognize a stable, owned custom style by its exact identifier and name."""
    return any(spec.style_id == style_id and spec.name == name
               for spec in (*_STYLE_SPECS, _WPS_DATE_LINE, *_LETTERHEAD_STYLE_SPECS))


def ensure_document_styles(
    document,
    rules: Sequence[StyleRule] | None,
    settings: PageSettings | None,
    *,
    style_profile: str = STYLE_PROFILE_DOCXTOOL,
) -> None:
    """Ensure stable structural paragraph styles exist in *document*.

    Styles carry paragraph defaults; visible text is still styled by the renderer.
    The WPS title also owns its configured size for protected line-break runs.
    This catalog never writes document runs or numbering definitions.
    """

    resolved_profile = normalize_style_profile(style_profile)
    resolved_rules = list(rules or [])
    resolved_settings = settings or PageSettings()
    styles_element = document.styles._element

    specs = _STYLE_SPECS
    if resolved_profile == STYLE_PROFILE_WPS_BUILTIN:
        specs += (_WPS_DATE_LINE,)
    for spec in specs:
        if resolved_profile == STYLE_PROFILE_WPS_BUILTIN and spec.style_id in {
            "DCT-Body", "DCT-Heading1", "DCT-Heading2", "DCT-Heading3", "DCT-Heading4",
        }:
            continue  # Native WPS paragraph styles are the canonical owners.
        style = _get_or_create_style(styles_element, spec)
        rule = _rule_at(resolved_rules, spec.rule_index)
        _replace_ppr(style, _build_ppr(spec, rule, resolved_settings))
        if resolved_profile == STYLE_PROFILE_WPS_BUILTIN:
            if spec.style_id == "DCT-Title":
                # Writer must not format ranges across protected manual breaks. They
                # inherit the title's size, not Normal's, without changing any run.
                rpr = style.get_or_add_rPr()
                size = rpr.get_or_add_sz()
                cs_size = rpr.find(qn("w:szCs"))
                if cs_size is None:
                    cs_size = OxmlElement("w:szCs")
                    size.addnext(cs_size)
                half_points = str(round(rule.font_size_pt * 2))
                for field in (size, cs_size):
                    field.set(qn("w:val"), half_points)
            hide_docxtool_style_in_gallery(style)

    if resolved_profile == STYLE_PROFILE_WPS_BUILTIN:
        weights = {spec.style_id: _rule_at(resolved_rules, spec.rule_index).bold for spec in _WPS_BUILTIN_STYLE_SPECS}
        for spec in _WPS_BUILTIN_STYLE_SPECS:
            style = _required_builtin_style(styles_element, spec.style_id)
            rule = _rule_at(resolved_rules, spec.rule_index)
            _replace_ppr(style, _build_ppr(spec, rule, resolved_settings))
            western_font = _rule_at(resolved_rules, 7).font
            base = style.find(qn("w:basedOn"))
            inherited_bold = weights.get(base.get(qn("w:val")), False) if base is not None else False
            _replace_rpr(style, _rule_rpr(rule, western_font=western_font, inherited_bold=inherited_bold))
            show_builtin_style_in_gallery(style, priority=_WPS_BUILTIN_STYLE_SPECS.index(spec) + 1)


def ensure_letterhead_styles(
    document,
    rules: Sequence[StyleRule] | None,
    settings: PageSettings | None,
    *,
    mark_format: dict | None = None,
) -> None:
    """Create the managed letterhead styles only when a letterhead is generated."""
    mark_format = mark_format or default_letterhead_config()

    resolved_rules = list(rules or [])
    resolved_settings = settings or PageSettings()
    styles_element = document.styles._element
    base = document.styles.default(WD_STYLE_TYPE.PARAGRAPH)
    base_style_id = base.style_id if base is not None else None
    for spec in _LETTERHEAD_STYLE_SPECS:
        style = _get_or_create_style(styles_element, spec, base_style_id=base_style_id)
        ppr = _build_ppr(spec, _rule_at(resolved_rules, spec.rule_index), resolved_settings)
        if spec.style_id == "DCT-LetterheadMark":
            # Single line spacing is a relative line rule, not 42pt exact.
            spacing = ppr.find(qn("w:spacing"))
            spacing.set(qn("w:line"), "240")
            spacing.set(qn("w:lineRule"), "auto")
        _replace_ppr(style, ppr)
        _replace_rpr(style, _letterhead_rpr(spec.style_id, _rule_at(resolved_rules, spec.rule_index), mark_format))
        hide_docxtool_style_in_gallery(style)


_STYLE_METADATA_ORDER = (
    "name", "aliases", "basedOn", "next", "link", "autoRedefine", "hidden",
    "uiPriority", "semiHidden", "unhideWhenUsed", "qFormat", "locked",
    "personal", "personalCompose", "personalReply", "rsid", "pPr", "rPr", "tblPr",
)


def _gallery_child(style, name: str):
    tag = qn("w:" + name)
    child = style.find(tag)
    if child is not None:
        return child
    child = OxmlElement("w:" + name)
    rank = _STYLE_METADATA_ORDER.index(name)
    for index, sibling in enumerate(style):
        local = sibling.tag.rsplit("}", 1)[-1]
        if local in _STYLE_METADATA_ORDER and _STYLE_METADATA_ORDER.index(local) > rank:
            style.insert(index, child)
            return child
    style.append(child)
    return child


def hide_docxtool_style_in_gallery(style) -> None:
    """Hide only tool-managed styles from WPS/Word quick-style galleries."""
    for name in ("qFormat", "unhideWhenUsed"):
        child = style.find(qn("w:" + name))
        if child is not None:
            style.remove(child)
    _gallery_child(style, "semiHidden")
    _gallery_child(style, "uiPriority").set(qn("w:val"), "99")


def show_builtin_style_in_gallery(style, *, priority: int) -> None:
    """Make the actual OOXML built-in style a recommended native quick style."""
    for name in ("hidden", "semiHidden"):
        child = style.find(qn("w:" + name))
        if child is not None:
            style.remove(child)
    _gallery_child(style, "uiPriority").set(qn("w:val"), str(priority))
    _gallery_child(style, "qFormat")
    _gallery_child(style, "unhideWhenUsed")


def _rule_at(rules: Sequence[StyleRule], index: int) -> StyleRule:
    if 0 <= index < len(rules):
        return rules[index]
    return StyleRule.default_for_row(index)


def _get_or_create_style(styles_element, spec: _ParagraphStyleSpec, *, base_style_id="Normal"):
    def inherit(style):
        if base_style_id is not None:
            _ensure_child_value(style, "w:basedOn", base_style_id)
        else:
            base = style.find(qn("w:basedOn"))
            if base is not None:
                style.remove(base)

    for style in styles_element.findall(qn("w:style")):
        if style.get(qn("w:styleId")) == spec.style_id:
            _ensure_child_value(style, "w:name", spec.name)
            inherit(style)
            return style

    style = OxmlElement("w:style")
    style.set(qn("w:type"), "paragraph")
    style.set(qn("w:styleId"), spec.style_id)
    styles_element.append(style)
    _ensure_child_value(style, "w:name", spec.name)
    inherit(style)
    return style


def _required_builtin_style(styles_element, style_id: str):
    for style in styles_element.findall(qn("w:style")):
        if style.get(qn("w:styleId")) == style_id:
            return style
    raise ExportError(f"WPS_BUILTIN_STYLE_MISSING:{style_id}")


def _ensure_child_value(parent, tag: str, value: str):
    element = parent.find(qn(tag))
    if element is None:
        element = OxmlElement(tag)
        parent.append(element)
    element.set(qn("w:val"), value)
    return element


def _replace_ppr(style, ppr) -> None:
    old = style.find(qn("w:pPr"))
    if old is not None:
        style.remove(old)
    style.append(ppr)


def _replace_rpr(style, rpr) -> None:
    old = style.find(qn("w:rPr"))
    if old is not None:
        style.remove(old)
    style.append(rpr)


def _letterhead_rpr(style_id: str, rule: StyleRule, mark_format: dict):
    rpr = OxmlElement("w:rPr")
    fonts = OxmlElement("w:rFonts")
    if style_id == "DCT-LetterheadMark":
        font_name, size_pt = mark_format["mark_font_name"], mark_format["mark_font_size_pt"]
    elif style_id in {"DCT-DocumentNumber", "DCT-SignerLine"}:
        # Signer labels use the paragraph base. Each name has its own run.
        font_name, size_pt = mark_format["document_number_font_name"], mark_format["document_number_font_size_pt"]
    else:
        font_name, size_pt = "仿宋_GB2312", rule.font_size_pt or 16
    fonts.set(qn("w:eastAsia"), font_name)
    fonts.set(qn("w:ascii"), font_name)
    fonts.set(qn("w:hAnsi"), font_name)
    fonts.set(qn("w:cs"), font_name)
    fonts.set(qn("w:hint"), "eastAsia")
    rpr.append(fonts)
    size = OxmlElement("w:sz")
    size_cs = OxmlElement("w:szCs")
    half_points = int(round(size_pt * 2))
    size.set(qn("w:val"), str(half_points))
    size_cs.set(qn("w:val"), str(half_points))
    rpr.extend((size, size_cs))
    if style_id == "DCT-LetterheadMark":
        color = OxmlElement("w:color")
        color.set(qn("w:val"), mark_format["mark_color"])
        rpr.append(color)
    return rpr


def _rule_rpr(rule: StyleRule, *, western_font: str | None = None, inherited_bold: bool = False):
    rpr = OxmlElement("w:rPr")
    # Explicit RGB black prevents inherited/theme heading colors from leaking
    # into WPS native Normal/Heading1-4. Letterhead red has its own owner.
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "000000")
    rpr.append(color)
    fonts = OxmlElement("w:rFonts")
    fonts.set(qn("w:eastAsia"), rule.font)
    fonts.set(qn("w:ascii"), western_font or rule.font)
    fonts.set(qn("w:hAnsi"), western_font or rule.font)
    fonts.set(qn("w:cs"), western_font or rule.font)
    fonts.set(qn("w:hint"), "eastAsia")
    rpr.append(fonts)

    half_points = str(int(round(rule.font_size_pt * 2)))
    size = OxmlElement("w:sz")
    size.set(qn("w:val"), half_points)
    size_cs = OxmlElement("w:szCs")
    size_cs.set(qn("w:val"), half_points)
    rpr.extend((size, size_cs))

    # The setting is absolute. OOXML style weights toggle the base style,
    # unlike direct run weights; never flip a heading when Normal is bold.
    for tag in ("w:b", "w:bCs"):
        bold = OxmlElement(tag)
        bold.set(qn("w:val"), "1" if bool(rule.bold) != inherited_bold else "0")
        rpr.append(bold)
    return rpr


def _build_ppr(spec: _ParagraphStyleSpec, rule: StyleRule, settings: PageSettings):
    ppr = OxmlElement("w:pPr")

    if spec.keep_with_next:
        ppr.append(OxmlElement("w:keepNext"))
        ppr.append(OxmlElement("w:keepLines"))

    # Heading styles can be reused from the native gallery. Keep the body's
    # break on the paragraph: Normal also parents unrelated user styles.
    if spec in _WPS_BUILTIN_STYLE_SPECS and spec.outline_level is not None:
        _ensure_child_value(ppr, "w:pageBreakBefore", "1" if rule.page_break_before else "0")

    if spec.outline_level is not None:
        outline = OxmlElement("w:outlineLvl")
        outline.set(qn("w:val"), str(spec.outline_level))
        ppr.append(outline)

    if spec.style_id == "DCT-Responsibility" and rule.key_value_follow_body:
        # Opting into body layout also updates the reusable style definition.
        spec = replace(spec, alignment=None, first_line_indent=None)
    alignment = spec.alignment or getattr(rule, "alignment", "")
    jc_value = _ALIGNMENT_TO_JC.get(alignment, "left")
    jc = OxmlElement("w:jc")
    jc.set(qn("w:val"), jc_value)
    ppr.append(jc)

    first_line_indent = (
        spec.first_line_indent
        if spec.first_line_indent is not None
        else float(getattr(rule, "first_line_indent", 0.0) or 0.0)
    )
    indent = _indent_element(first_line_indent, rule.font_size_pt)
    if spec.first_line_indent is None:
        # Keep the gallery definition in sync with the direct paragraph.
        # An omitted side is not a request to clear an inherited value.
        for side in ("left", "right"):
            if getattr(rule, side + "_indent_explicit"):
                chars = getattr(rule, side + "_indent")
                indent.set(qn("w:" + side + "Chars"), str(round(chars * 100)))
                indent.set(qn("w:" + side), str(round(chars * round(rule.font_size_pt * 20))))
    ppr.append(indent)
    ppr.append(_spacing_element(rule, settings))

    return ppr


def _indent_element(first_line_indent: float, size_pt: float):
    chars = max(float(first_line_indent or 0.0), 0.0)
    ind = OxmlElement("w:ind")
    ind.set(qn("w:firstLineChars"), str(int(round(chars * 100))))
    ind.set(qn("w:firstLine"), str(int(round(chars * round(size_pt * 20)))))
    return ind


def _spacing_element(rule: StyleRule, settings: PageSettings):
    line_twips = _line_spacing_twips(settings)
    before_value = getattr(rule, "spacing_before", None)
    after_value = getattr(rule, "spacing_after", None)
    before_lines = float(
        getattr(settings, "space_before_line", 0.0) if before_value is None else before_value
    )
    after_lines = float(
        getattr(settings, "space_after_line", 0.0) if after_value is None else after_value
    )

    spacing = OxmlElement("w:spacing")
    spacing.set(qn("w:before"), str(int(round(before_lines * line_twips))))
    spacing.set(qn("w:after"), str(int(round(after_lines * line_twips))))
    spacing.set(qn("w:beforeLines"), str(int(round(before_lines * 100))))
    spacing.set(qn("w:afterLines"), str(int(round(after_lines * 100))))
    rule_twips = line_spacing_to_twips(f"styles[{rule.row_index}].line_spacing_pt", rule.line_spacing_pt) if rule.line_spacing_pt is not None else line_twips
    spacing.set(qn("w:line"), str(rule_twips))
    spacing.set(qn("w:lineRule"), "exact")
    return spacing


def _line_spacing_twips(settings: PageSettings) -> int:
    return line_spacing_to_twips("page.line_spacing_pt", settings.line_spacing_value)


__all__ = ["ensure_document_styles", "ensure_letterhead_styles", "hide_docxtool_style_in_gallery"]
