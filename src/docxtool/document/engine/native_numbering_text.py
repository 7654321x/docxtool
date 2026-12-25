"""Render source Word/WPS numbering as editable text without renumbering it.

Only numbering facts captured at import are used; missing or unsupported
levels fail closed rather than silently dropping the visible sequence.
"""
from __future__ import annotations

import re

from docx.oxml.ns import qn

from docxtool.document.engine.numbering import chinese_integer


_TOKEN = re.compile(r"%([1-9])")


def _roman(value: int) -> str:
    if value <= 0 or value >= 4000:
        raise ValueError("NATIVE_NUMBERING_TEXT_UNSUPPORTED")
    chunks = ((1000, "M"), (900, "CM"), (500, "D"), (400, "CD"),
              (100, "C"), (90, "XC"), (50, "L"), (40, "XL"),
              (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I"))
    result = []
    for number, letters in chunks:
        count, value = divmod(value, number)
        result.append(letters * count)
    return "".join(result)


def _letters(value: int) -> str:
    if value <= 0:
        raise ValueError("NATIVE_NUMBERING_TEXT_UNSUPPORTED")
    result = ""
    while value:
        value, remainder = divmod(value - 1, 26)
        result = chr(65 + remainder) + result
    return result


def _format_number(value: int, number_format: str) -> str:
    if not isinstance(value, int) or value < 0:
        raise ValueError("NATIVE_NUMBERING_TEXT_UNSUPPORTED")
    if number_format == "decimal":
        return str(value)
    if number_format == "decimalZero":
        return f"{value:02d}"
    if number_format == "chineseCounting":
        return chinese_integer(value)
    if number_format == "upperLetter":
        return _letters(value)
    if number_format == "lowerLetter":
        return _letters(value).lower()
    if number_format == "upperRoman":
        return _roman(value)
    if number_format == "lowerRoman":
        return _roman(value).lower()
    raise ValueError("NATIVE_NUMBERING_TEXT_UNSUPPORTED")


def _level_format(native, level_index: int) -> str:
    """Read the effective w:numFmt, including an optional lvlOverride."""
    if level_index == native.ilvl:
        return native.num_fmt
    level = None
    for override in native.num_xml.findall(qn("w:lvlOverride")):
        if override.get(qn("w:ilvl")) == str(level_index):
            level = override.find(qn("w:lvl"))
            if level is not None:
                break
    if level is None:
        for candidate in native.abstract_num_xml.findall(qn("w:lvl")):
            if candidate.get(qn("w:ilvl")) == str(level_index):
                level = candidate
                break
    if level is None:
        raise ValueError("NATIVE_NUMBERING_TEXT_UNSUPPORTED")
    fmt = level.find(qn("w:numFmt"))
    if fmt is None or not fmt.get(qn("w:val")):
        raise ValueError("NATIVE_NUMBERING_TEXT_UNSUPPORTED")
    return fmt.get(qn("w:val"))


class NativeNumberingText:
    """Cache exact source ordinals and their hierarchy before exporting."""

    def __init__(self, paragraphs):
        levels = {}
        self._contexts = {}
        for paragraph in paragraphs:
            native = getattr(getattr(paragraph, "features", None), "native_numbering", None)
            if native is None:
                continue
            key = (native.num_id, native.ilvl)
            for previous in tuple(levels):
                if previous[0] == native.num_id and previous[1] > native.ilvl:
                    levels.pop(previous)
            levels[key] = native.ordinal
            self._contexts[id(native)] = dict(levels)

    def prefix(self, native) -> str:
        if native is None:
            return ""
        context = self._contexts.get(id(native))
        if context is None or native.ilvl < 0 or native.ilvl > 8:
            raise ValueError("NATIVE_NUMBERING_TEXT_UNSUPPORTED")
        template = native.lvl_text
        if not isinstance(template, str):
            raise ValueError("NATIVE_NUMBERING_TEXT_UNSUPPORTED")
        if native.num_fmt == "none" and not template:
            return ""
        if not template or (native.num_fmt == "none" and _TOKEN.search(template)):
            raise ValueError("NATIVE_NUMBERING_TEXT_UNSUPPORTED")
        if native.num_fmt == "bullet":
            # The common Symbol-font PUA bullet is not an ordinary glyph in
            # the configured heading font. Transcribe its visible counterpart.
            if template == "\uf0b7":
                return "•"
            if template in {"•", "●", "○", "■", "□", "▪", "▫", "–", "-"}:
                return template
            raise ValueError("NATIVE_NUMBERING_TEXT_UNSUPPORTED")

        def replace(match):
            level_index = int(match.group(1)) - 1
            number = context.get((native.num_id, level_index))
            if number is None:
                raise ValueError("NATIVE_NUMBERING_TEXT_UNSUPPORTED")
            return _format_number(number, _level_format(native, level_index))

        result = _TOKEN.sub(replace, template)
        if re.search(r"%[0-9]", result):
            raise ValueError("NATIVE_NUMBERING_TEXT_UNSUPPORTED")
        return result
