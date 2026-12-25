"""Independent, exact-build effective evidence for preserved font fields.

The 30321 owned-output witnesses checked inherited values against native
WPS getters. Only Bold, Size, RGB Color and the three measured font slots
are admitted; the latter require both measured language options enabled.
"""
from __future__ import annotations

from functools import lru_cache
import re

from lxml import etree as E

from .native_font_packets import PacketUnsupported, W, part_xml, supported, w

EFFECTIVE_BUILD = "12.1.0.30321"
FONT_SLOTS = {
    "NameAscii": ("ascii", "asciiTheme"),
    "NameOther": ("hAnsi", "hAnsiTheme"),
    "NameFarEast": ("eastAsia", "eastAsiaTheme"),
}
EFFECTIVE_KEYS = frozenset(("Bold", "Size", "Color")) | frozenset(FONT_SLOTS)
FONT_NAME = re.compile(r"[^\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]{1,128}\Z")
UNKNOWN = object()
MEASURE = re.compile(r"[1-9][0-9]{0,4}\Z")
ALLOWED_RPR = {
    "rFonts", "b", "bCs", "i", "iCs", "color", "sz", "szCs", "spacing", "u", "vertAlign", "lang",
    "kern", "position", "w", "fitText", "eastAsianLayout", "noProof", "snapToGrid",
    "caps", "smallCaps", "strike", "dstrike", "shadow", "outline", "emboss", "imprint",
    "highlight", "shd", "em", "effect", "bdr",
}
SLOT_ATTRIBUTES = {
    w(name) for name in ("ascii", "hAnsi", "eastAsia", "cs", "hint",
                         "asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme", "csTheme")
}
LANGUAGES = {"val": {"en-US", "zh-CN"}, "eastAsia": {"zh-CN"}, "bidi": {"ar-SA"}}


def _child(node, key):
    matches = node.findall(w(key)) if node is not None else []
    supported(len(matches) <= 1)
    return matches[0] if matches else None


def _scalar(node):
    supported(node is not None and not len(node) and not (node.text or "").strip()
              and set(node.attrib) <= {w("val")})
    return node.get(w("val"))


def _reference(node, key):
    found = _child(node, key)
    if found is None:
        return None
    value = _scalar(found)
    supported(bool(value))
    return value


def _layer(rpr, *, direct=False):
    if rpr is None:
        return {}
    seen = {}
    for child in rpr:
        supported(isinstance(child.tag, str) and E.QName(child).namespace == W)
        name = E.QName(child).localname
        supported(name in ALLOWED_RPR and name not in seen and not len(child)
                  and not (child.text or "").strip())
        if name == "rFonts":
            supported(set(child.attrib) <= SLOT_ATTRIBUTES
                      and child.get(w("hint")) in (None, "eastAsia", "default"))
        if name == "lang":
            # The measured neutral paragraph-style/default language context
            # is accepted; explicit run language/shaping is not inferred.
            supported(not direct and set(child.attrib) <= {w(key) for key in LANGUAGES}
                      and all(value in LANGUAGES[E.QName(attr).localname]
                              for attr, value in child.attrib.items()))
        supported(name not in ("position", "w", "fitText", "eastAsianLayout"))
        seen[name] = child
    return seen


def _safe_ppr(ppr):
    if ppr is None:
        return
    supported(all(isinstance(node.tag, str) and E.QName(node).namespace == W for node in ppr))
    supported(not any(_child(ppr, key) is not None for key in ("numPr", "sectPr", "bidi", "cnfStyle", "pPrChange")))
    mark = _child(ppr, "rPr")
    # No guess that the paragraph mark controls content-run formatting.
    supported(mark is None or not len(mark))


def _flag(value):
    if value in (None, "1", "true", "on"):
        return True
    if value in ("0", "false", "off"):
        return False
    raise PacketUnsupported("WPS_NATIVE_PACKET_UNSUPPORTED")


def _bold(default, styles, direct):
    if "b" in direct:
        return _flag(_scalar(direct["b"]))
    base = default.get("b")
    declarations = tuple(layer["b"] for layer in styles if "b" in layer)
    if not declarations:
        # Explicit docDefault false is evidence; omission is not.
        return UNKNOWN if base is None else _flag(_scalar(base))
    # Repeated and explicit-off style toggles are not reliable WPS evidence.
    if len(declarations) != 1 or not _flag(_scalar(declarations[0])):
        return UNKNOWN
    if base is not None and _flag(_scalar(base)):
        return UNKNOWN
    return True


def _size(layers):
    result = UNKNOWN
    for layer in layers:
        align = layer.get("vertAlign")
        if align is not None and _scalar(align) != "baseline":
            return UNKNOWN
        if "sz" in layer:
            value = _scalar(layer["sz"])
            result = int(value) / 2 if isinstance(value, str) and MEASURE.fullmatch(value) else UNKNOWN
    return result


def _color(layers):
    result = UNKNOWN
    for layer in layers:
        node = layer.get("color")
        if node is None:
            continue
        value = node.get(w("val"))
        result = UNKNOWN
        if (set(node.attrib) == {w("val")} and isinstance(value, str)
                and re.fullmatch("[0-9a-fA-F]{6}", value)):
            result = int(value[4:] + value[2:4] + value[:2], 16)
    return result


def _font_slot(layers, key):
    slot, theme = FONT_SLOTS[key]
    result = UNKNOWN
    for layer in layers:
        fonts = layer.get("rFonts")
        if fonts is None:
            continue
        # Themes are never resolved or guessed. A later explicit declaration
        # for this slot can override an unresolved lower-precedence theme.
        if w(theme) in fonts.attrib:
            result = UNKNOWN
            continue
        value = fonts.get(w(slot))
        if value is not None:
            result = value if FONT_NAME.fullmatch(value) and value.strip() == value else UNKNOWN
    return result


def _value_map(default, styles, direct, *, font_options=False):
    layers = (default, *styles, direct)
    result = {}
    for key, resolver in (
        ("Bold", lambda: _bold(default, styles, direct)),
        ("Size", lambda: _size(layers)),
        ("Color", lambda: _color(layers)),
    ):
        try:
            value = resolver()
        except (PacketUnsupported, ValueError):
            value = UNKNOWN
        if value is not UNKNOWN:
            result[key] = value
    if font_options:
        for key in FONT_SLOTS:
            value = _font_slot(layers, key)
            if value is not UNKNOWN:
                result[key] = value
    return result


class EffectiveContext:
    """Resolve the actual snapshot's canonical style and explicit run layers."""

    def __init__(self, root, *, font_options=False):
        self.font_options = font_options is True
        styles = part_xml(root, "/word/styles.xml", "styles", required=False)
        supported(styles is not None)
        supported(not any(node.tag in {w("rtl"), w("cs"), w("bidi")}
                          or (node.tag == w("rFonts") and node.get(w("hint")) == "cs")
                          for node in styles.iter()))
        defaults = _child(styles, "docDefaults")
        self.font_default = _layer(_child(_child(defaults, "rPrDefault"), "rPr"))
        self.para_default = _child(_child(defaults, "pPrDefault"), "pPr")
        self.by_id, self.default = {}, {}
        for style in styles.findall(w("style")):
            name, kind = style.get(w("styleId")), style.get(w("type"))
            supported(name and name not in self.by_id and kind in ("paragraph", "character", "table", "numbering"))
            self.by_id[name] = style
            if style.get(w("default")) in ("1", "true", "on"):
                supported(kind not in self.default)
                self.default[kind] = name
        supported("paragraph" in self.default)
        self.chain = lru_cache(maxsize=None)(self._chain)
        self.layers = lru_cache(maxsize=None)(self._layers)
        self.values_cache = {}
        char = self.default.get("character")
        if char is not None:
            # Non-neutral default character styles have uncertain precedence.
            for node in self.chain(char, "character"):
                rpr = _child(node, "rPr")
                supported(rpr is None or not len(rpr))

    def _chain(self, ident, kind):
        visited, nodes = set(), []
        while ident is not None:
            node = self.by_id.get(ident)
            supported(node is not None and ident not in visited and node.get(w("type")) == kind and len(visited) < 64)
            supported(all(isinstance(child.tag, str) and E.QName(child).namespace == W for child in node))
            visited.add(ident)
            nodes.append(node)
            ident = _reference(node, "basedOn")
        return tuple(reversed(nodes))

    def _layers(self, ident):
        chain = self.chain(ident, "paragraph")
        for ppr in (self.para_default, *(_child(node, "pPr") for node in chain)):
            _safe_ppr(ppr)
        return tuple(_layer(_child(node, "rPr")) for node in chain)

    def paragraph(self, para):
        ppr = _child(para, "pPr")
        _safe_ppr(ppr)
        ident = _reference(ppr, "pStyle") or self.default["paragraph"]
        return ident, self.layers(ident)

    def values(self, paragraph, rpr):
        ident, layers = paragraph
        try:
            stamp = (ident, E.tostring(rpr, method="c14n", exclusive=True) if rpr is not None else b"")
        except E.C14NError:
            return {}
        if stamp not in self.values_cache:
            try:
                self.values_cache[stamp] = _value_map(
                    self.font_default, layers, _layer(rpr, direct=True), font_options=self.font_options,
                )
            except PacketUnsupported:
                self.values_cache[stamp] = {}
        return self.values_cache[stamp]