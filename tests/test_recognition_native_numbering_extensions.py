"""Additional OOXML Chinese numbering contracts and negative heading evidence."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from docxtool.document.recognition.numbering import native_numbering_heading_level


@pytest.mark.parametrize("fmt", (
    "chineseCounting", "chineseCountingThousand", "ideographTraditional",
    "ideographDigital", "chineseLegalSimplified", "chineseLegalTraditional",
))
@pytest.mark.parametrize("text,expected", (
    ("%1、", 1), ("（%1）", 2),
))
def test_chinese_word_heading_template_exact(fmt, text, expected):
    native = SimpleNamespace(num_fmt=fmt, lvl_text=text, ilvl=0)
    assert native_numbering_heading_level(native) == expected


@pytest.mark.parametrize("fmt,text", (
    ("decimal", "%1、"),
    ("bullet", "%1、"),
    ("chineseLegalSimplified", "%1.%2、"),
    ("chineseCounting", "%1）、"),
    ("chineseCounting", "%2、"),
))
def test_other_list_templates_are_not_force_promoted(fmt, text):
    native = SimpleNamespace(num_fmt=fmt, lvl_text=text, ilvl=0)
    assert native_numbering_heading_level(native) is None
