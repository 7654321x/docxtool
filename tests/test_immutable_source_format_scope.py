"""Scope source-style memoization to one read-only document traversal."""

from __future__ import annotations

import logging
from contextlib import nullcontext
from unittest.mock import patch

import pytest
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from lxml import etree

from docxtool.document import effective_format
from docxtool.document.configuration.models import StyleRule
from docxtool.document.importer import DocxImporter
from docxtool.document.pipeline import document_pipeline


def _fixture(size=13, character_font="Latin A"):
    document = Document()
    base = document.styles.add_style("Test Format Base", WD_STYLE_TYPE.PARAGRAPH)
    base.font.size = Pt(size)
    base.font.italic = True
    style = document.styles.add_style("Test Format Paragraph", WD_STYLE_TYPE.PARAGRAPH)
    style.base_style = base
    emphasis = document.styles.add_style("Test Format Character", WD_STYLE_TYPE.CHARACTER)
    emphasis.font.name = character_font
    emphasis.font.bold = True
    for _ in range(2):
        paragraph = document.add_paragraph(style=style)
        paragraph.add_run("A")
        direct = paragraph.add_run("B")
        direct.style = emphasis
        direct.bold = False
        direct.underline = True
        direct.font.size = Pt(19)
        direct.font.name = "Direct Latin"
        direct._r.rPr.rFonts.set(qn("w:eastAsia"), "Direct East Asia")
        inherited = paragraph.add_run("C")
        inherited.style = emphasis
        inherited.underline = False
    return document


def _values(paragraph):
    context = effective_format.ParagraphFormatContext(paragraph)
    return tuple(
        effective_format.resolve_effective_run_format(run, paragraph, context)
        for run in paragraph.runs
    )


def test_source_scope_preserves_every_run_and_provenance_without_mutating_xml():
    document = _fixture()
    paragraphs = document.paragraphs
    baseline = [_values(paragraph) for paragraph in paragraphs]
    original_xml = etree.tostring(document.element)
    original_styles = etree.tostring(document.styles.element)

    with effective_format.immutable_source_formats(document.part):
        scoped = [_values(paragraph) for paragraph in paragraphs]

    # Compare the entire effective dataclass, including sources and warnings,
    # not just one property or the first run of a paragraph.
    assert scoped == baseline
    assert scoped[0][0].font_size_pt == 13.0
    assert scoped[0][0].italic is True
    assert scoped[0][1].font_size_pt == 19.0
    assert scoped[0][1].ascii_font_name == "Direct Latin"
    assert scoped[0][1].east_asia_font_name == "Direct East Asia"
    assert scoped[0][1].bold is False and scoped[0][1].underline is True
    assert scoped[0][2].bold is True and scoped[0][2].underline is False
    assert scoped[0][2].ascii_font_name == "Latin A"
    assert scoped[0][2].font_size_pt == 13.0
    assert etree.tostring(document.element) == original_xml
    assert etree.tostring(document.styles.element) == original_styles


def test_source_scope_reuses_only_own_document_and_restores_outer_scope():
    outer = _fixture(16, "Outer Latin")
    inner = _fixture(22, "Inner Latin")
    outer_baseline = [_values(p) for p in outer.paragraphs]
    inner_baseline = [_values(p) for p in inner.paragraphs]

    # Both documents deliberately reuse the same raw paragraph/character IDs.
    assert outer.paragraphs[0]._p.style == inner.paragraphs[0]._p.style
    assert outer.paragraphs[0].runs[2]._r.style == inner.paragraphs[0].runs[2]._r.style
    assert outer_baseline != inner_baseline
    with patch.object(
        effective_format, "_theme_fonts", wraps=effective_format._theme_fonts,
    ) as lookup:
        with effective_format.immutable_source_formats(outer.part):
            assert _values(outer.paragraphs[0]) == outer_baseline[0]
            assert lookup.call_count == 1
            # Looking at another part while the outer scope is active must
            # not use the outer document's definitions or theme.
            assert _values(inner.paragraphs[0]) == inner_baseline[0]
            assert lookup.call_count == 2
            with effective_format.immutable_source_formats(inner.part):
                assert [_values(p) for p in inner.paragraphs] == inner_baseline
                assert lookup.call_count == 3
            assert _values(outer.paragraphs[1]) == outer_baseline[1]
            assert lookup.call_count == 3
        # A later independent traversal of that same part is not cached.
        assert _values(outer.paragraphs[1]) == outer_baseline[1]
        assert lookup.call_count == 4


def test_source_scope_is_cleared_after_exception_and_style_edits():
    document = _fixture()
    with pytest.raises(RuntimeError, match="abort traversal"):
        with effective_format.immutable_source_formats(document.part):
            assert _values(document.paragraphs[0])[0].font_size_pt == 13.0
            raise RuntimeError("abort traversal")

    # If the scope leaked, the cached ancestry object could retain stale
    # basedOn chains. Change the parent style and the character style name.
    replacement = document.styles.add_style("New Format Base", WD_STYLE_TYPE.PARAGRAPH)
    replacement.font.size = Pt(18)
    document.styles["Test Format Paragraph"].base_style = replacement
    document.styles["Test Format Character"].font.name = "Second Latin"
    document.styles["Test Format Character"].name = "Renamed Format Character"
    paragraph = document.paragraphs[1]
    after = _values(paragraph)
    assert after[0].font_size_pt == 18.0
    assert after[2].ascii_font_name == "Second Latin"
    assert after[2].character_style_name == "Renamed Format Character"
    with effective_format.immutable_source_formats(document.part):
        assert _values(paragraph) == after
    assert effective_format._SOURCE_FORMAT_SCOPE.get() is None


def test_source_scope_does_not_alias_missing_or_wrong_type_style_ids():
    document = _fixture()
    paragraphs = []
    paragraph_style = document.styles["Test Format Paragraph"].style_id
    character_style = document.styles["Test Format Character"].style_id
    for paragraph_id in (None, "missing-p", character_style, paragraph_style):
        paragraph = document.add_paragraph()
        if paragraph_id is not None:
            paragraph._p.get_or_add_pPr().get_or_add_pStyle().val = paragraph_id
        for run_id in (None, "missing-c", paragraph_style, character_style):
            run = paragraph.add_run("same")
            if run_id is not None:
                run._r.get_or_add_rPr().get_or_add_rStyle().val = run_id
        paragraphs.append(paragraph)
    # Include a repeated invalid style and a valid style after the invalid
    # ones to catch accidental cache keys based on resolved default alone.
    paragraphs.extend(document.paragraphs[:2])
    baseline = [_values(p) for p in paragraphs]
    with effective_format.immutable_source_formats(document.part):
        assert [_values(p) for p in paragraphs] == baseline


def test_source_scope_reads_empty_rpr_and_unknown_boolean_as_before():
    document = _fixture()
    paragraph = document.add_paragraph()
    paragraph.add_run("A")._r.get_or_add_rPr()
    paragraph.add_run("B")._r.get_or_add_rPr().append(OxmlElement("w:b"))
    paragraph.add_run("C")._r.get_or_add_rPr().get_or_add_rStyle().val = "not-found"
    expected = _values(paragraph)
    assert expected[0].bold is None
    assert expected[1].bold is True
    with effective_format.immutable_source_formats(document.part):
        assert _values(paragraph) == expected


def test_source_scope_memoizes_positive_theme_and_style_ancestry_once():
    document = _fixture()
    baseline = [_values(p) for p in document.paragraphs]
    with patch.object(
        effective_format, "_theme_fonts", wraps=effective_format._theme_fonts,
    ) as theme_lookup, patch.object(
        effective_format, "_doc_default_rpr", wraps=effective_format._doc_default_rpr,
    ) as defaults_lookup, patch.object(
        effective_format, "_style_chain", wraps=effective_format._style_chain,
    ) as style_lookup:
        with effective_format.immutable_source_formats(document.part):
            assert [_values(p) for p in document.paragraphs] == baseline
        assert theme_lookup.call_count == 1
        assert defaults_lookup.call_count == 1
        # One paragraph chain and two character chains (default/styled).
        assert style_lookup.call_count == 3


@pytest.mark.parametrize("broken_theme", [False, True])
def test_source_scope_does_not_memoize_empty_or_malformed_theme(broken_theme, caplog):
    document = _fixture()
    theme = next(
        part for part in document.part.package.parts
        if str(part.partname).endswith("/theme/theme1.xml")
    )
    if broken_theme:
        theme._blob = b"<theme><broken></theme>"
    else:
        theme._blob = (
            b'<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            b'<a:themeElements><a:fontScheme><a:minorFont>'
            b'<a:latin typeface="" /><a:ea typeface="" />'
            b'</a:minorFont></a:fontScheme></a:themeElements></a:theme>'
        )
    baseline = [_values(p) for p in document.paragraphs]
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="docx_tool.document.effective_format"):
        with patch.object(
            effective_format, "_theme_fonts", wraps=effective_format._theme_fonts,
        ) as lookup:
            with effective_format.immutable_source_formats(document.part):
                assert [_values(p) for p in document.paragraphs] == baseline
            assert lookup.call_count == len(document.paragraphs)
    warning_count = sum(
        getattr(record, "event", "") == "document.import.theme_fonts.read.failed"
        for record in caplog.records
    )
    assert warning_count == (2 if broken_theme else 0)


def test_official_import_uses_source_scope_only_for_physical_traversal(tmp_path, monkeypatch):
    source = tmp_path / "source.docx"
    _fixture().save(source)

    importer = DocxImporter()
    rules = StyleRule.from_config()
    with monkeypatch.context() as inactive:
        inactive.setattr(document_pipeline, "immutable_source_formats", lambda _part: nullcontext())
        with patch.object(
            effective_format, "_doc_default_rpr", wraps=effective_format._doc_default_rpr,
        ) as original_lookup:
            baseline = importer.load(str(source), rules)

    with patch.object(
        effective_format, "_doc_default_rpr", wraps=effective_format._doc_default_rpr,
    ) as lookup:
        actual = importer.load(str(source), rules)
    assert 1 <= lookup.call_count < original_lookup.call_count
    assert [p.text for p in actual.paragraphs] == [p.text for p in baseline.paragraphs]
    assert [p.type_id for p in actual.paragraphs] == [p.type_id for p in baseline.paragraphs]
    assert [p.features.source_run_spans for p in actual.paragraphs] == [
        p.features.source_run_spans for p in baseline.paragraphs
    ]
    assert effective_format._SOURCE_FORMAT_SCOPE.get() is None
