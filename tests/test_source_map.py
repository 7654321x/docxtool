"""Source identity, logical splits and UTF-16 coordinates never become WPS ranges."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
import pytest

from docxtool.document.importing.physical_document import load_physical_document
from docxtool.document.importing.source_map import (
    LogicalSourceSpan,
    SourceAnchor,
    SourceMap,
)


def test_body_and_binding_indexes_do_not_conflate_table_or_section():
    doc = Document()
    doc.add_paragraph("甲")
    doc.add_table(rows=1, cols=1)
    doc.add_paragraph("乙")
    physical = load_physical_document(doc)
    a, table, b, section = physical.blocks

    assert [(x.block_index, x.body_index, x.source_block_index,
             x.physical_paragraph_index) for x in physical.blocks] == [
        (0, 0, 0, 0), (1, 1, 1, None),
        (2, 2, 2, 1), (3, 3, None, None),
    ]
    assert a.source_id != table.source_id != b.source_id
    assert physical.source_map.anchor(table.source_id).kind == "table"
    assert all("text" not in entry for entry in physical.snapshot())
    assert all("host" not in entry for entry in physical.snapshot())
    assert section.source_id.endswith("3:root")


def test_nested_sdt_has_one_body_slot_but_multiple_source_blocks():
    doc = Document()
    doc.add_paragraph("外部")
    control = OxmlElement("w:sdt")
    properties = OxmlElement("w:sdtPr")
    part = OxmlElement("w:docPartObj")
    gallery = OxmlElement("w:docPartGallery")
    gallery.set(qn("w:val"), "Table of Contents")
    part.append(gallery)
    properties.append(part)
    control.append(properties)
    content = OxmlElement("w:sdtContent")
    content.append(OxmlElement("w:p"))
    content.append(OxmlElement("w:tbl"))
    control.append(content)
    doc.element.body.insert(-1, control)

    view = load_physical_document(doc, expand_sdt=True)
    outer, paragraph, table, section = view.blocks
    assert (outer.body_index, paragraph.body_index, table.body_index,
            section.body_index) == (0, 1, 1, 2)
    assert (outer.source_block_index, paragraph.source_block_index,
            table.source_block_index) == (0, 1, 2)
    assert paragraph.source_id != table.source_id
    assert paragraph.source_id.endswith("1:0")
    assert table.source_id.endswith("1:1")
    assert paragraph.container_kind == table.container_kind == "toc"
    assert section.source_block_index is None


def test_emoji_utf16_splits_are_bidirectional_and_non_overlapping():
    # '甲🙂乙' occupies four UTF-16 code units, not three Python chars.
    anchor = SourceAnchor(
        source_id="/word/document.xml#0:root",
        part_uri="/word/document.xml", body_index=0, block_index=0,
        kind="paragraph", source_block_index=0, physical_paragraph_index=0,
        raw_utf16_length=4,
    )
    spans = (
        LogicalSourceSpan("heading", anchor.source_id, 0, 1),
        LogicalSourceSpan("emoji", anchor.source_id, 1, 3),
        LogicalSourceSpan("body", anchor.source_id, 3, 4),
    )
    mapping = SourceMap((anchor,), spans)
    assert mapping.logical_to_physical("emoji") == (spans[1],)
    assert mapping.physical_to_logical(anchor.source_id) == spans
    assert mapping.logical_to_physical("missing") == ()
    assert mapping.snapshot()[0]["source_id"] == anchor.source_id
    with pytest.raises((AttributeError, TypeError)):
        mapping._anchors_by_id["hijack"] = anchor
    with pytest.raises(FrozenInstanceError):
        mapping.spans = ()
    assert mapping.with_spans(spans[:1]).logical_to_physical("body") == ()


@pytest.mark.parametrize("spans,code", [
    ((LogicalSourceSpan("a", "missing", 0, 1),), "SOURCE_SPAN_REFERENCE_INVALID"),
    ((LogicalSourceSpan("a", "a", 2, 5),), "SOURCE_SPAN_RANGE_INVALID"),
    ((LogicalSourceSpan("a", "a", 0, 3),
      LogicalSourceSpan("b", "a", 2, 4)), "SOURCE_SPAN_OVERLAP"),
])
def test_invalid_source_spans_fail_closed(spans, code):
    anchor = SourceAnchor(
        source_id="a", part_uri="/word/document.xml", body_index=0,
        block_index=0, kind="paragraph", source_block_index=0,
        physical_paragraph_index=0, raw_utf16_length=4,
    )
    with pytest.raises(ValueError, match=code):
        SourceMap((anchor,), spans)


def test_multiple_logical_fragments_may_resolve_one_source():
    anchor = SourceAnchor(
        source_id="a", part_uri="/word/document.xml", body_index=0,
        block_index=0, kind="paragraph", source_block_index=0,
        physical_paragraph_index=0,
    )
    spans = (
        LogicalSourceSpan("title", "a", 0, 5),
        LogicalSourceSpan("body", "a", 5, 20),
    )
    result = SourceMap((anchor,), spans)
    assert len(result.physical_to_logical("a")) == 2
    assert len(result.logical_to_physical("title")) == 1
