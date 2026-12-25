"""Optional Chinese line-breaking controls for Official DOCX output.

This changes paragraph properties only. It never converts punctuation text;
the existing punctuation normalization has a separate independent switch.
"""
from __future__ import annotations

from collections.abc import Mapping

from docx.oxml import OxmlElement
from docx.oxml.ns import qn


# ISO/IEC 29500-1 defaults when neither the paragraph, its styles nor
# docDefaults define the option. For wordWrap, ON wraps by whole word;
# OFF permits a line break between Western characters.
SOURCE_LAYOUT_DEFAULTS = {"wordWrap": True, "topLinePunct": False, "autoSpaceDE": True,
                          "autoSpaceDN": True, "adjustRightInd": True, "textAlignment": "auto"}
_LAYOUT_FLAG_VALUES = {None: True, "1": True, "on": True, "true": True, "0": False, "off": False, "false": False}
_LAYOUT_ALIGNMENT_VALUES = frozenset(("auto", "top", "center", "baseline", "bottom"))
_LAYOUT_PPR_SEQUENCE = (
    "wordWrap", "overflowPunct", "topLinePunct", "autoSpaceDE", "autoSpaceDN", "bidi", "adjustRightInd",
    "snapToGrid", "spacing", "ind", "contextualSpacing", "mirrorIndents", "suppressOverlap", "jc",
    "textDirection", "textAlignment", "textboxTightWrap", "outlineLvl", "divId", "cnfStyle", "rPr", "sectPr", "pPrChange",
)


class SourceLayoutError(ValueError):
    """An observed layout option cannot be interpreted without guessing."""

    def __init__(self, name):
        self.property_name = name
        super().__init__("Invalid source paragraph layout property: " + name)


def source_layout_value(ppr, node, name):
    if (len(ppr.findall(node.tag)) != 1 or len(node) or node.text is not None
            or set(node.attrib) - {qn("w:val")}):
        raise SourceLayoutError(name)
    value = node.get(qn("w:val"))
    if name == "textAlignment" and value in _LAYOUT_ALIGNMENT_VALUES:
        return value
    if name != "textAlignment" and value in _LAYOUT_FLAG_VALUES:
        return _LAYOUT_FLAG_VALUES[value]
    raise SourceLayoutError(name)


def _source_layout_values(ppr):
    if ppr is None:
        return {}
    return {name: source_layout_value(ppr, node, name)
            for name in SOURCE_LAYOUT_DEFAULTS if (node := ppr.find(qn("w:" + name))) is not None}


def paragraph_source_layout(paragraph, *, include_direct=True, style=None):
    """Resolve only declared options (on/off is not an OOXML style toggle)."""
    defaults = paragraph.part.document.styles._element.find(
        "/".join(qn("w:" + name) for name in ("docDefaults", "pPrDefault", "pPr")))
    lineage, seen = [], set()
    style = paragraph.style if style is None else style
    while style is not None and style.style_id not in seen:
        seen.add(style.style_id)
        lineage.append(style._element.find(qn("w:pPr")))
        style = style.base_style
    settings = _source_layout_values(defaults)
    for node in reversed(lineage):
        settings.update(_source_layout_values(node))
    if include_direct:
        settings.update(_source_layout_values(paragraph._p.pPr))
    return settings


def preserve_paragraph_source_layout(paragraph, values):
    if not values:
        return
    ppr = paragraph._p.get_or_add_pPr()
    for name, value in values.items():
        node = OxmlElement("w:" + name)
        node.set(qn("w:val"), "1" if value is True else "0" if value is False else value)
        ppr.insert_element_before(node, *("w:" + key for key in
            _LAYOUT_PPR_SEQUENCE[_LAYOUT_PPR_SEQUENCE.index(name) + 1:]))


def _set_flag(paragraph, name: str, enabled: bool) -> None:
    ppr = paragraph._p.get_or_add_pPr()
    tag = qn("w:" + name)
    children = list(ppr.findall(tag))
    if children:
        element = children[0]
        for duplicate in children[1:]:
            ppr.remove(duplicate)
    else:
        element = OxmlElement("w:" + name)
        # Insert before all properties that follow either flag in the OOXML
        # paragraph-property sequence. Existing earlier nodes stay unchanged.
        after = (
            ("w:wordWrap", "w:overflowPunct", "w:topLinePunct")
            if name == "kinsoku" else ("w:topLinePunct",)
        )
        later = after + (
            "w:autoSpaceDE", "w:autoSpaceDN", "w:bidi", "w:adjustRightInd",
            "w:snapToGrid", "w:spacing", "w:ind", "w:contextualSpacing",
            "w:mirrorIndents", "w:suppressOverlap", "w:jc",
            "w:textDirection", "w:textAlignment", "w:outlineLvl",
            "w:cnfStyle", "w:rPr", "w:sectPr", "w:pPrChange",
        )
        ppr.insert_element_before(element, *later)
    element.set(qn("w:val"), "1" if enabled else "0")


def _container_paragraphs(container, seen: set[int]):
    for paragraph in container.paragraphs:
        marker = id(paragraph._p)
        if marker not in seen:
            seen.add(marker)
            yield paragraph
    for table in container.tables:
        for row in table.rows:
            for cell in row.cells:
                yield from _container_paragraphs(cell, seen)


def apply_chinese_line_break_rules(document, options: Mapping | None = None, *, selected_body=None) -> int:
    """Apply optional kinsoku/overflow properties without changing any text.

    Disabled is a strict no-op. Scope controls top-level body, tables and
    independent header/footer stories separately. A page selection never
    owns a table or a header/footer, even when the full-document profile does.
    """
    opts = dict(options or {})
    if opts.get("enabled", False) is not True:
        return 0
    scope = dict(opts.get("scope") or {})
    if selected_body is not None:
        scope = {"body": scope.get("body", True)}
    seen: set[int] = set()
    paragraphs = []
    if scope.get("body", True):
        for para in document.paragraphs if selected_body is None else selected_body:
            marker = id(para._p)
            if marker not in seen:
                seen.add(marker)
                paragraphs.append(para)
    if scope.get("tables", False):
        for table in document.tables:
            for row in table.rows:
                for cell in row.cells:
                    paragraphs.extend(_container_paragraphs(cell, seen))
    if scope.get("headers", False) or scope.get("footers", False):
        for section in document.sections:
            names = []
            if scope.get("headers", False):
                names += ["header", "first_page_header", "even_page_header"]
            if scope.get("footers", False):
                names += ["footer", "first_page_footer", "even_page_footer"]
            for name in names:
                story = getattr(section, name)
                if not story.is_linked_to_previous:
                    paragraphs.extend(_container_paragraphs(story, seen))
    changed = 0
    for para in paragraphs:
        if not para.text.strip():
            continue
        _set_flag(para, "kinsoku", True)
        _set_flag(para, "overflowPunct", False)
        changed += 1
    return changed
