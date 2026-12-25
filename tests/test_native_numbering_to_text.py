"""Regression for exact native-numbering-to-editable-text conversion."""
from __future__ import annotations

import zipfile

import pytest
from docx import Document
from lxml import etree

from docxtool.document.engine import export_doc
from tests.test_native_numbering import (
    W_NS,
    _append_numbering_definition,
    _apply_numbering,
    _load,
)


def _has_native_numbering(path):
    with zipfile.ZipFile(path) as archive:
        document_xml = etree.fromstring(archive.read("word/document.xml"))
    return bool(document_xml.findall(".//w:numPr", W_NS))


def test_original_five_and_six_survive_as_editable_text(tmp_path):
    source = tmp_path / "native-five-six.docx"
    output = tmp_path / "native-five-six-converted.docx"
    document = Document()
    document.add_paragraph("测试材料", style="Title")
    document.add_paragraph("前言说明。")
    _append_numbering_definition(
        document, num_id=81, abstract_num_id=81,
        levels=((0, "chineseCounting", "（%1）", 1),),
        start_override=(0, 5),
    )
    for body in ("第五项工作", "第六项工作"):
        para = document.add_paragraph(body)
        _apply_numbering(para, 81)
        document.add_paragraph("后续正文。")
    document.save(source)
    source_bytes = source.read_bytes()
    rules, settings, features, data = _load(source, True)
    assert [p.features.native_numbering.ordinal for p in data.paragraphs if p.features.native_numbering] == [5, 6]

    stats = export_doc(data, rules, settings, str(output), numbering_options=features["numbering"])
    assert source.read_bytes() == source_bytes
    assert [p.text for p in Document(output).paragraphs if p.text.endswith("项工作")] == [
        "（五）第五项工作", "（六）第六项工作",
    ]
    assert stats["native_numbering_converted"] == 2
    assert _has_native_numbering(output) is False


def test_nested_source_parent_and_child_number_values_are_not_recomputed(tmp_path):
    source = tmp_path / "native-multilevel.docx"
    output = tmp_path / "native-multilevel-converted.docx"
    document = Document()
    document.add_paragraph("测试材料", style="Title")
    document.add_paragraph("前言说明。")
    _append_numbering_definition(
        document, num_id=82, abstract_num_id=82,
        levels=((0, "decimal", "第%1章", 3), (1, "decimal", "%1.%2 ", 1)),
    )
    for level, body in (
        (0, "总则"), (1, "适用范围"), (1, "办理程序"),
        (0, "附则"), (1, "施行日期"),
    ):
        para = document.add_paragraph(body)
        _apply_numbering(para, 82, level)
    document.save(source)
    rules, settings, features, data = _load(source, False)
    stats = export_doc(data, rules, settings, str(output), numbering_options=features["numbering"])

    rendered = [p.text for p in Document(output).paragraphs]
    for value in ("第3章总则", "3.1 适用范围", "3.2 办理程序", "第4章附则", "4.1 施行日期"):
        assert value in rendered
    assert stats["native_numbering_converted"] == 5
    assert _has_native_numbering(output) is False


def test_unsupported_number_format_fails_closed_without_losing_source(tmp_path):
    source = tmp_path / "native-unsupported.docx"
    output = tmp_path / "native-unsupported-output.docx"
    document = Document()
    document.add_paragraph("测试材料", style="Title")
    _append_numbering_definition(
        document, num_id=83, abstract_num_id=83,
        levels=((0, "ordinal", "%1.", 1),),
    )
    para = document.add_paragraph("不可安全转换的编号")
    _apply_numbering(para, 83)
    document.save(source)
    source_bytes = source.read_bytes()
    rules, settings, features, data = _load(source, True)

    with pytest.raises(Exception, match="NATIVE_NUMBERING_TEXT_UNSUPPORTED"):
        export_doc(data, rules, settings, str(output), numbering_options=features["numbering"])
    assert source.read_bytes() == source_bytes
    assert output.exists() is False
