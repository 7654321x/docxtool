"""Cross-coordinate identity bridge never grants a WPS editor Range."""

from __future__ import annotations

from dataclasses import replace

from docx import Document
import pytest

from docxtool.document.importing.physical_document import load_physical_document
from docxtool.sdk.binding import bind_physical_paragraphs
from docxtool.sdk.source_mapping import SourceHostMapError, bridge_physical_bindings


def _snapshot(texts):
    return {
        "schema_version": "host-snapshot-v1",
        "integration_contract_version": "integration-contract-v1",
        "snapshot_id": "synthetic-snap",
        "document_identity": "synthetic-doc",
        "document_revision": "synthetic-rev",
        "host": {"kind": "wps"},
        "text_contract_version": "host-text-v1",
        "offset_encoding": "utf16_code_unit",
        "paragraphs": [
            {
                "host_paragraph_id": "main:{:06d}".format(i),
                "host_paragraph_index": i,
                "story_id": "main",
                "story_type": "main",
                "story_paragraph_index": i,
                "section_index": 0,
                "is_in_table": False,
                "raw_text": text,
            }
            for i, text in enumerate(texts)
        ],
    }


def _physical(*values):
    doc = Document()
    for value in values:
        if value is None:
            doc.add_table(rows=1, cols=1)
        else:
            doc.add_paragraph(value)
    physical = load_physical_document(doc, expand_sdt=True)
    from docxtool.document.importing.binding_view import build_binding_view
    return physical.source_map, build_binding_view(physical).legacy_source_paragraphs()


def test_source_block_to_host_id_is_not_host_index_and_is_never_editor_range():
    mapping, paragraphs = _physical("标题🙂", None, "正文")
    host = _snapshot(["标题🙂", "正文"])
    bound = bind_physical_paragraphs(paragraphs, host)
    links = bridge_physical_bindings(mapping, bound, host)
    assert [(x.source_block_index, x.host_paragraph_index) for x in links] == [(0, 0), (2, 1)]
    assert links[1].source_id == mapping.anchors[2].source_id
    assert links[1].physical_paragraph_index == 1
    assert all(x.range_verified is False for x in links)
    assert [x.host_paragraph_id for x in links] == ["main:000000", "main:000001"]


def test_duplicate_text_does_not_create_fictitious_host_range():
    mapping, paragraphs = _physical("重复", "重复")
    host = _snapshot(["重复", "重复"])
    bound = bind_physical_paragraphs(paragraphs, host)
    links = bridge_physical_bindings(mapping, bound, host)
    for link, item in zip(links, bound):
        assert link.status == item.status
        if item.status not in {"matched_unique", "matched_review"}:
            assert link.host_paragraph_index is None
            assert link.range_verified is False


def test_mismatched_host_identity_fails_closed():
    mapping, paragraphs = _physical("唯一正文")
    host = _snapshot(["唯一正文"])
    bound = bind_physical_paragraphs(paragraphs, host)
    assert bound[0].status in {"matched_unique", "matched_review"}
    tampered = replace(bound[0], host_paragraph_id="main:wrong")
    with pytest.raises(SourceHostMapError, match="SOURCE_HOST_TARGET_MISMATCH"):
        bridge_physical_bindings(mapping, (tampered,), host)


def test_missing_or_duplicate_source_anchor_fails_closed():
    mapping, paragraphs = _physical("唯一正文")
    host = _snapshot(["唯一正文"])
    bound = bind_physical_paragraphs(paragraphs, host)
    with pytest.raises(SourceHostMapError, match="SOURCE_HOST_SOURCE_MISSING"):
        bridge_physical_bindings(
            mapping,
            (replace(bound[0], source_physical_paragraph_index=42),),
            host,
        )
    with pytest.raises(SourceHostMapError, match="SOURCE_HOST_BINDING_DUPLICATE"):
        bridge_physical_bindings(mapping, (bound[0], bound[0]), host)


def test_review_alignment_is_not_upgraded_to_range_permission():
    mapping, paragraphs = _physical("甲  乙")
    host = _snapshot(["甲 乙"])
    bound = bind_physical_paragraphs(paragraphs, host)
    links = bridge_physical_bindings(mapping, bound, host)
    assert links[0].status in {"matched_review", "unmatched", "ambiguous"}
    assert links[0].range_verified is False
