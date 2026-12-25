"""Resolve Word run formatting without mistaking inherited values for false.

``python-docx`` exposes direct properties conveniently, but a value of
``None`` means "not specified here", not "disabled".  Recognition needs the
effective value and its provenance so a logical fragment can safely use style
evidence without claiming that an unformatted run explicitly requested it.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import cached_property
import logging
from typing import Dict, Iterable, Optional, Tuple

from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph
from docx.text.run import Run
from lxml import etree

from docxtool.document.diagnostics.logging import log_event
from docxtool.ooxml import parse_xml


_LOGGER = logging.getLogger("docx_tool.document.effective_format")


# Keep recognition policy in one place.  A partial run map is useful evidence,
# but it must not be presented to a host integration as a complete format map.
FORMAT_COVERAGE_CONFIRMED = 0.80

_DRAWING_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
_FALSE_VALUES = frozenset(("0", "false", "off", "no", "none"))


@dataclass(frozen=True)
class EffectiveRunFormat:
    """Effective properties and where Word supplied each value.

    Boolean values are deliberately three-state: ``None`` means unknown,
    while ``False`` means an effective false value was explicitly found in a
    direct property or inherited style/default chain.
    """

    east_asia_font_name: Optional[str]
    ascii_font_name: Optional[str]
    font_size_pt: Optional[float]
    bold: Optional[bool]
    italic: Optional[bool]
    underline: Optional[bool]
    character_style_name: str
    sources: Tuple[str, ...]
    explicit: bool
    inherited: bool
    known: bool
    warnings: Tuple[str, ...]


def _xml_child(element, name):
    return element.find(qn(name)) if element is not None else None


def _style_rpr(style):
    element = getattr(style, "element", None)
    return _xml_child(element, "w:rPr")


def _style_chain(style, first_source: str) -> Iterable[Tuple[str, object]]:
    """Yield a style then its ``basedOn`` ancestors without cycles."""
    seen = set()
    current = style
    source = first_source
    while current is not None:
        style_id = getattr(current, "style_id", None) or id(current)
        if style_id in seen:
            break
        seen.add(style_id)
        rpr = _style_rpr(current)
        if rpr is not None:
            yield source, rpr
        current = getattr(current, "base_style", None)
        source = "based_on"


def _doc_default_rpr(paragraph):
    styles = getattr(getattr(paragraph, "part", None), "styles", None)
    styles_element = getattr(styles, "element", None)
    defaults = _xml_child(styles_element, "w:docDefaults")
    default = _xml_child(defaults, "w:rPrDefault")
    return _xml_child(default, "w:rPr")


def _theme_fonts(paragraph) -> Dict[str, str]:
    """Return the usable typefaces declared by the package theme.

    A theme can legitimately leave East Asian typefaces empty.  In that case
    the resolver leaves the value unknown instead of guessing a system font.
    """
    package = getattr(getattr(paragraph, "part", None), "package", None)
    for part in getattr(package, "parts", ()):
        if not str(getattr(part, "partname", "")).endswith("/theme/theme1.xml"):
            continue
        try:
            root = parse_xml(part.blob)
            scheme = root.find(".//{%s}fontScheme" % _DRAWING_NS)
            if scheme is None:
                return {}
            values = {}
            for prefix, tag in (("major", "majorFont"), ("minor", "minorFont")):
                group = scheme.find("{%s}%s" % (_DRAWING_NS, tag))
                if group is None:
                    continue
                latin = group.find("{%s}latin" % _DRAWING_NS)
                east_asia = group.find("{%s}ea" % _DRAWING_NS)
                if latin is not None and latin.get("typeface"):
                    values[prefix + "HAnsi"] = latin.get("typeface")
                    values[prefix + "Ascii"] = latin.get("typeface")
                if east_asia is not None and east_asia.get("typeface"):
                    values[prefix + "EastAsia"] = east_asia.get("typeface")
            return values
        except (AttributeError, TypeError, etree.XMLSyntaxError) as exc:
            log_event(
                _LOGGER,
                logging.WARNING,
                "document.import.theme_fonts.read.failed",
                "读取 DOCX 主题字体失败，继续使用可用的直接及样式字体事实",
                module="document",
                component="import",
                fields={"stage": "theme_fonts"},
                error=exc,
            )
            return {}
    return {}


def _font_value(rpr, names: Tuple[str, ...], theme_fonts: Dict[str, str]):
    fonts = _xml_child(rpr, "w:rFonts")
    if fonts is None:
        return None
    for name in names:
        value = fonts.get(qn("w:" + name))
        if value:
            return value
        themed = fonts.get(qn("w:" + name + "Theme"))
        if themed:
            return theme_fonts.get(themed)
    return None


def _size_value(rpr) -> Optional[float]:
    element = _xml_child(rpr, "w:sz")
    value = element.get(qn("w:val")) if element is not None else None
    try:
        return float(value) / 2.0 if value is not None else None
    except (TypeError, ValueError):
        return None


def _boolean_value(rpr, name: str) -> Optional[bool]:
    element = _xml_child(rpr, "w:" + name)
    if element is None:
        return None
    value = (element.get(qn("w:val")) or "true").strip().lower()
    return value not in _FALSE_VALUES


def _direct_property_present(rpr, name: str) -> bool:
    return _xml_child(rpr, "w:" + name) is not None


def _first_value(candidates, getter):
    for source, rpr in candidates:
        value = getter(rpr)
        if value is not None:
            return value, source
    return None, ""


class _SourceFormatScope:
    """Shared definition inputs only; never memoize direct formatting or resolved runs."""

    def __init__(self, part):
        self.part = part
        self.characters = {}
        self.inherited = {}
        self.theme = None


_SOURCE_FORMAT_SCOPE = ContextVar("docxtool_source_format_scope", default=None)


@contextmanager
def immutable_source_formats(part):
    """The private source body traversal is read-only and ends before export."""
    token = _SOURCE_FORMAT_SCOPE.set(_SourceFormatScope(part))
    try:
        yield
    finally:
        _SOURCE_FORMAT_SCOPE.reset(token)


class ParagraphFormatContext:
    """Read shared formatting once during one immutable paragraph traversal."""

    def __init__(self, paragraph):
        self.paragraph = paragraph
        scope = _SOURCE_FORMAT_SCOPE.get()
        self._scope = scope if (scope is not None and type(paragraph) is Paragraph
                                and paragraph.part is scope.part) else None
        self._characters = self._scope.characters if self._scope is not None else {}

    @cached_property
    def theme_fonts(self):
        if self._scope is None:
            return _theme_fonts(self.paragraph)
        if self._scope.theme is not None:
            return self._scope.theme
        fonts = _theme_fonts(self.paragraph)
        # Do not suppress existing warnings on malformed theme XML.
        if fonts:
            self._scope.theme = fonts
        return fonts

    @cached_property
    def inherited(self):
        scope = self._scope
        if scope is not None:
            style_id = self.paragraph._p.style
            if style_id in scope.inherited:
                return scope.inherited[style_id]
        fields = list(_style_chain(getattr(self.paragraph, "style", None), "paragraph_style"))
        default = _doc_default_rpr(self.paragraph)
        if default is not None:
            fields.append(("doc_defaults", default))
        if scope is not None:
            scope.inherited[style_id] = fields
        return fields

    def character(self, run):
        # python-docx resolves the raw style ID (including None) against the
        # same document part for all runs of this paragraph.
        key = run._r.style if isinstance(run, Run) else object()
        if key not in self._characters:
            style = getattr(run, "style", None)
            self._characters[key] = (
                str(getattr(style, "name", "") or ""), tuple(_style_chain(style, "character_style"))
            )
        return self._characters[key]

    def font_slot(self, run, name):
        """Resolve a single font slot without falling back to another script."""
        fields = [("direct_run", run._r.rPr), *self.character(run)[1], *self.inherited]
        for source, props in fields:
            if props is None:
                continue
            fonts = props.findall(qn("w:rFonts"))
            if len(fonts) > 1:
                return None, source
            if not fonts:
                continue
            theme = fonts[0].get(qn("w:" + name + "Theme"))
            if theme is not None:
                return self.theme_fonts.get(theme), source
            value = fonts[0].get(qn("w:" + name))
            if value is not None:
                return value or None, source
        return None, None


def resolve_effective_run_format(run, paragraph, context=None) -> EffectiveRunFormat:
    """Resolve effective text properties for a ``python-docx`` run.

    The function intentionally never mutates the document.  It is safe for
    the importer and SDK paths that need format evidence only.
    """
    direct_rpr = getattr(getattr(run, "_r", None), "rPr", None)
    candidates = []
    if direct_rpr is not None:
        candidates.append(("direct_run", direct_rpr))

    if context is None or context.paragraph is not paragraph:
        context = ParagraphFormatContext(paragraph)
    character_style_name, character_fields = context.character(run)
    candidates.extend(character_fields)
    candidates.extend(context.inherited)

    theme_fonts = context.theme_fonts
    east_asia, east_source = _first_value(
        candidates,
        lambda rpr: _font_value(rpr, ("eastAsia", "cs", "ascii", "hAnsi"), theme_fonts),
    )
    ascii_name, ascii_source = _first_value(
        candidates,
        lambda rpr: _font_value(rpr, ("ascii", "hAnsi", "cs", "eastAsia"), theme_fonts),
    )
    size, size_source = _first_value(candidates, _size_value)
    bold, bold_source = _first_value(candidates, lambda rpr: _boolean_value(rpr, "b"))
    italic, italic_source = _first_value(candidates, lambda rpr: _boolean_value(rpr, "i"))
    underline, underline_source = _first_value(candidates, lambda rpr: _boolean_value(rpr, "u"))

    explicit = bool(direct_rpr is not None and any((
        _direct_property_present(direct_rpr, "rFonts"),
        _direct_property_present(direct_rpr, "sz"),
        _direct_property_present(direct_rpr, "b"),
        _direct_property_present(direct_rpr, "i"),
        _direct_property_present(direct_rpr, "u"),
    )))
    property_sources = tuple(source for source in (
        east_source, ascii_source, size_source, bold_source, italic_source, underline_source,
    ) if source)
    inherited = bool(property_sources) and not explicit and any(
        source != "direct_run" for source in property_sources
    )
    warnings = []
    if not property_sources:
        warnings.append("FORMAT_UNKNOWN")
    elif not east_asia and not ascii_name:
        warnings.append("FONT_UNKNOWN")
    if any(source == "doc_defaults" for source in property_sources):
        warnings.append("FORMAT_INHERITED_FROM_DOC_DEFAULTS")
    return EffectiveRunFormat(
        east_asia_font_name=east_asia,
        ascii_font_name=ascii_name,
        font_size_pt=size,
        bold=bold,
        italic=italic,
        underline=underline,
        character_style_name=character_style_name,
        sources=tuple(dict.fromkeys(property_sources)),
        explicit=explicit,
        inherited=inherited,
        known=bool(property_sources),
        warnings=tuple(dict.fromkeys(warnings)),
    )
