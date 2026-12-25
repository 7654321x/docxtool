from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import io

from docx import Document
from docx.enum.text import WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from lxml import etree
import pytest

from apps.wps.control.native_blank_cleanup import (
    BlankDeletion,
    plan_redundant_blank_deletions,
    plan_title_adjacent_blanks,
    project_body_after_title_blank_deletions,
    project_host_rows_after_title_blank_deletions,
    verify_title_blank_only_projection,
    verify_formatted_title_blank_projection,
    remap_title_blank_source_indexes,
    project_body_after_blank_deletions,
)
from docxtool.document.source_tape import utf16_length


def _sample(texts=("正文📚", "", "", "", "下一段"), *, anchors=(0, 4)):
    doc = Document()
    for text in texts:
        doc.add_paragraph(text)
    return doc, set(anchors)


def _rows(doc):
    rows, start = [], 0
    for i, p in enumerate(doc.paragraphs):
        end = start + utf16_length(p.text) + 1
        rows.append(dict(host_paragraph_index=i, range_start=start, range_end=end,
                         story_type="main", is_in_table=False, raw_text=p.text))
        start = end
    return rows


def _plan(doc, anchors, **kwargs):
    return plan_redundant_blank_deletions(doc, _rows(doc), body_anchor_indexes=anchors, **kwargs)


def test_retains_one_blank_and_plans_reverse_host_ranges_without_mutating_source():
    doc, anchors = _sample()
    original = etree.tostring(doc._element.body)
    changes = _plan(doc, anchors)
    assert changes == (BlankDeletion(2, 2, 6, 7), BlankDeletion(1, 1, 5, 6))
    projected = project_body_after_blank_deletions(doc, changes)
    assert [p.text for p in doc.paragraphs] == ["正文📚", "", "", "", "下一段"]
    assert [p.text for p in projected.findall(qn("w:p"))] == ["正文📚", "", "下一段"]
    assert etree.tostring(doc._element.body) == original
    assert etree.tostring(projected[-2], method="c14n", exclusive=True) == etree.tostring(
        doc.paragraphs[4]._p, method="c14n", exclusive=True,
    )


def test_keeps_more_lines_when_required_by_current_settings():
    doc, anchors = _sample()
    assert _plan(doc, anchors, retain=2) == (BlankDeletion(1, 1, 5, 6),)
    assert not _plan(doc, anchors, retain=3)
    with pytest.raises(ValueError, match="WPS_BLANK_RETAIN_INVALID"):
        _plan(doc, anchors, retain=0)


@pytest.mark.parametrize("texts,anchors", [
    (("", "", "正文"), {2}),
    (("正文", "", ""), {0}),
    (("正文", "", "下一段"), {0, 2}),
    (("正文", "", "", "标题"), {0}),
    (("附件一", "", "", "标题"), set()),
    (("正文", "", " ", "", "下一段"), {0, 4}),
    (("正文", "", "　", "", "下一段"), {0, 4}),
    (("正文", "", "\t", "", "下一段"), {0, 4}),
    (("正文", "", "\n", "", "下一段"), {0, 4}),
])
def test_document_boundaries_single_empty_line_non_body_roles_and_source_characters(texts, anchors):
    doc, _ = _sample(texts)
    assert not _plan(doc, anchors)


@pytest.mark.parametrize("tag", [
    "drawing", "pict", "fldSimple", "fldChar", "sdt", "commentRangeStart",
    "bookmarkStart", "ins", "del", "proofErr", "footnoteReference", "br",
])
def test_protected_run_and_paragraph_content_stops_a_blank_sequence(tag):
    doc, anchors = _sample()
    doc.paragraphs[2]._p.append(OxmlElement("w:" + tag))
    assert not _plan(doc, anchors)


@pytest.mark.parametrize("tag", ["sectPr", "numPr", "framePr", "pageBreakBefore", "pPrChange", "rPr", "spacing"])
def test_explicit_blank_formatting_structure_is_untouched(tag):
    doc, anchors = _sample()
    doc.paragraphs[2]._p.get_or_add_pPr().append(OxmlElement("w:" + tag))
    assert not _plan(doc, anchors)


def test_table_or_nested_story_between_body_paragraphs_is_a_join_barrier():
    doc, anchors = _sample()
    table = doc.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "不改表格"
    doc.paragraphs[1]._p.addnext(table._tbl)
    assert not _plan(doc, anchors)
    assert table.cell(0, 0).text == "不改表格"


def test_explicit_default_style_and_truly_empty_run_are_eligible():
    doc, anchors = _sample()
    p = doc.paragraphs[1]
    p.style = doc.styles["Normal"]
    p.add_run()._r.append(OxmlElement("w:t"))
    assert len(_plan(doc, anchors)) == 2


def test_inherited_list_and_protected_scopes_are_excluded():
    doc, anchors = _sample()
    assert not _plan(doc, anchors, protected_indexes={2})
    assert not _plan(doc, anchors, protected_indexes={0})
    assert not _plan(doc, anchors, selected_host_indexes={1, 2, 3, 4})
    assert not _plan(doc, anchors, selected_host_indexes={0, 1, 2, 4})
    assert len(_plan(doc, anchors, selected_host_indexes=set(range(5)))) == 2
    style = doc.styles["Normal"]
    style._element.get_or_add_pPr().append(OxmlElement("w:numPr"))
    assert not _plan(doc, anchors)


@pytest.mark.parametrize("alterations", [
    {"range_end": 999}, {"host_paragraph_index": 999}, {"story_type": "footnote"},
    {"is_in_table": True}, {"raw_text": "\r"}, {"_terminal_section_break": True},
    {"is_table_row_end": True}, {"inline_picture_offsets": [0]}, {"range_start": 900},
])
def test_host_row_requires_original_adjacency_and_single_terminator_position(alterations):
    doc, anchors = _sample()
    rows = _rows(doc)
    rows[2].update(alterations)
    assert not plan_redundant_blank_deletions(doc, rows, body_anchor_indexes=anchors)


def test_projection_refuses_reordered_candidates_and_joining_nonempty_successor():
    doc, anchors = _sample()
    changes = _plan(doc, anchors)
    for forged in (tuple(reversed(changes)), (BlankDeletion(3, 3, 7, 8),), (BlankDeletion(4, 4, 8, 12),)):
        with pytest.raises(ValueError, match="WPS_BLANK_SOURCE_MAPPING"):
            project_body_after_blank_deletions(doc, forged)
    assert [p.text for p in doc.paragraphs] == ["正文📚", "", "", "", "下一段"]


def _title_doc(texts=("前文📚", "", "正文小标题", "", "下文 e\u0301\u200d💻", "")):
    doc, _ = _sample(texts)
    for i, point in enumerate(doc.paragraphs, 1):
        point._p.set(qn("w14:paraId"), f"{i:08X}")
    return doc


def _marker_properties(p, *, hint="eastAsia", language="zh-CN"):
    rpr = OxmlElement("w:rPr")
    fonts = OxmlElement("w:rFonts")
    fonts.set(qn("w:hint"), hint)
    rpr.append(fonts)
    if language:
        langs = OxmlElement("w:lang")
        langs.set(qn("w:eastAsia"), language)
        langs.set(qn("w:val"), "en-US")
        rpr.append(langs)
    p._p.get_or_add_pPr().append(rpr)
    return rpr


def _title_plan(doc, *, title2_indexes=(2,), rows=None, **kwargs):
    return plan_title_adjacent_blanks(
        doc, _rows(doc) if rows is None else rows, title2_indexes=title2_indexes, **kwargs
    )


def _project_into_clone(doc, edits):
    out = io.BytesIO()
    doc.save(out)
    cloned = Document(io.BytesIO(out.getvalue()))
    projected = project_body_after_title_blank_deletions(doc, edits)
    cloned._element.replace(cloned._element.body, projected)
    return cloned


def test_exact_short_title_metadata_gate_and_original_word_content():
    d = _title_doc()
    _marker_properties(d.paragraphs[1], language=None)
    _marker_properties(d.paragraphs[3])
    title = d.paragraphs[2]
    title.paragraph_format.space_before = Pt(14)
    title.paragraph_format.space_after = Pt(14)
    title.add_run("Ａ").bold = True
    # Shared WPS format bindings are not authority for where a short title is.
    d.paragraphs[0].style = "Heading 2"
    assert not _title_plan(d, title2_indexes=())
    orig = etree.tostring(d._element.body)
    rows = _rows(d)
    edits = _title_plan(d)
    assert [(op.source_index, op.title_index, op.side) for op in edits] == [
        (3, 2, "after"),
        (1, 2, "before"),
    ]
    assert all(op.end - op.start == 1 for op in edits)
    assert all(
        (op.start, op.end) == (rows[op.host_index]["range_start"], rows[op.host_index]["range_end"])
        for op in edits
    )
    clone = _project_into_clone(d, edits)
    verify_title_blank_only_projection(d, clone, edits)
    assert clone.paragraphs[1].paragraph_format.space_before == Pt(14)
    assert clone.paragraphs[1].paragraph_format.space_after == Pt(14)
    assert clone.paragraphs[1].runs[-1].bold is True
    assert [p.text for p in clone.paragraphs] == [rows[i]["raw_text"] for i in (0, 2, 4, 5)]
    assert [p._p.get(qn("w14:paraId")) for p in clone.paragraphs] == [
        "00000001",
        "00000003",
        "00000005",
        "00000006",
    ]
    assert _rows(clone) == project_host_rows_after_title_blank_deletions(rows, edits)
    assert etree.tostring(d._element.body) == orig
    assert not _plan(d, {0, 2, 4})  # keeps generic single-blank semantics


@pytest.mark.parametrize(
    "kind",
    [
        "literal_space",
        "fullwidth_space",
        "tab",
        "manual_line",
        "manual_column",
        "page",
        "page_before",
        "sectPr",
        "space_after",
        "real_run_font",
        "font_size",
        "duplicate_lang",
        "malformed_lang",
        "bad_hint",
        "revision",
        "bookmarkStart",
        "commentRangeStart",
        "inlineShapes",
        "drawing",
        "fldSimple",
        "sdt",
        "inline_hyperlink",
        "proofErr",
        "foreign_para_id",
    ],
)
def test_title_rule_preserves_actual_content_and_layout_even_if_the_row_looks_empty(kind):
    d = _title_doc()
    suspect = d.paragraphs[1]
    if kind in ("literal_space", "fullwidth_space", "tab", "manual_line"):
        suspect.add_run(
            {"literal_space": " ", "fullwidth_space": "　", "tab": "\t", "manual_line": "\n"}[kind]
        )
    elif kind in ("manual_column", "page"):
        suspect.add_run().add_break(WD_BREAK.COLUMN if kind == "manual_column" else WD_BREAK.PAGE)
    elif kind == "page_before":
        suspect.paragraph_format.page_break_before = True
    elif kind == "space_after":
        suspect.paragraph_format.space_after = Pt(16)
    elif kind == "sectPr":
        suspect._p.get_or_add_pPr().append(OxmlElement("w:sectPr"))
    elif kind in (
        "real_run_font",
        "font_size",
        "duplicate_lang",
        "malformed_lang",
        "bad_hint",
        "revision",
    ):
        meta = _marker_properties(
            suspect,
            hint="general" if kind == "bad_hint" else "eastAsia",
            language="not a language" if kind == "malformed_lang" else "zh-CN",
        )
        if kind == "real_run_font":
            meta[0].set(qn("w:ascii"), "SimulatedFont")
        if kind == "font_size":
            node = OxmlElement("w:sz")
            node.set(qn("w:val"), "48")
            meta.append(node)
        if kind == "duplicate_lang":
            meta.append(deepcopy(meta[1]))
        if kind == "revision":
            meta.append(OxmlElement("w:rPrChange"))
    elif kind in ("bookmarkStart", "commentRangeStart"):
        start = OxmlElement("w:" + kind)
        end = OxmlElement("w:" + kind.replace("Start", "End"))
        start.set(qn("w:id"), "77")
        end.set(qn("w:id"), "77")
        if kind == "bookmarkStart":
            start.set(qn("w:name"), "SyntheticBoundary")
        suspect._p.extend((start, end))
    elif kind == "foreign_para_id":
        suspect._p.set("{urn:unverified}paraId", "00000002")
    else:
        suspect._p.append(
            OxmlElement(
                "w:" + {"inline_hyperlink": "hyperlink", "inlineShapes": "object"}.get(kind, kind)
            )
        )
    assert [i.source_index for i in _title_plan(d)] == [3]
    assert suspect._p.get(qn("w14:paraId")) == "00000002"


def _stamp_bookmark(paragraph, tag="_GoBack", key="77", *, spanning=False):
    start, close = OxmlElement("w:bookmarkStart"), OxmlElement("w:bookmarkEnd")
    start.set(qn("w:name"), tag)
    start.set(qn("w:id"), key)
    close.set(qn("w:id"), key)
    paragraph._p.insert(0, start)
    paragraph._p.insert(len(paragraph._p) if spanning else 1, close)


def test_only_proven_singleton_nav_bookmark_can_be_on_title_anchor():
    d = _title_doc()
    _stamp_bookmark(d.paragraphs[2])
    e = _title_plan(d)
    assert [i.source_index for i in e] == [3, 1]
    clone = _project_into_clone(d, e)
    assert clone.paragraphs[1]._p.find(qn("w:bookmarkStart")) is not None
    for other, spanning, target, expected in [
        ("UserBookmark", False, 2, []),
        ("_GoBack", True, 2, []),
        ("_GoBack", False, 1, [3]),
    ]:
        d = _title_doc()
        _stamp_bookmark(d.paragraphs[target], other, spanning=spanning)
        assert [i.source_index for i in _title_plan(d)] == expected
    d = _title_doc()
    _stamp_bookmark(d.paragraphs[2], key="88")
    _stamp_bookmark(d.paragraphs[4], key="89")
    assert not _title_plan(d)


@pytest.mark.parametrize(
    "para_id,may_delete",
    [
        ("00000000", False),
        ("80000000", False),
        ("1", False),
        ("00000004", False),
        ("ffffffff", False),
        ("0000000b", True),
    ],
)
def test_title_blank_para_id_is_checked_not_treated_as_generic_metadata(para_id, may_delete):
    d = _title_doc()
    d.paragraphs[1]._p.set(qn("w14:paraId"), para_id)
    found = _title_plan(d)
    assert (1 in {op.source_index for op in found}) is may_delete


def test_frozen_page_scope_and_table_boundary_disallow_side_expansion():
    d = _title_doc()
    d.paragraphs[4].paragraph_format.page_break_before = True
    bound_original = _rows(d)
    original_selected = {0, 1, 2}
    ops = _title_plan(d, rows=bound_original, selected_host_indexes=original_selected)
    assert [op.source_index for op in ops] == [1]
    projected = project_host_rows_after_title_blank_deletions(bound_original, ops)
    assert [r["raw_text"] for r in projected] == [
        "前文📚",
        "正文小标题",
        "",
        "下文 e\u0301\u200d💻",
        "",
    ]
    assert original_selected == {0, 1, 2}
    assert not _title_plan(d, selected_host_indexes={1, 3})
    assert not _title_plan(d, selected_host_indexes={2})
    assert not _title_plan(d, protected_indexes={1})
    table = d.add_table(rows=1, cols=1)
    d.paragraphs[1]._p.addprevious(table._tbl)
    assert not _title_plan(d)


def test_selection_with_host_table_rows_rebinds_ids_and_utf16_without_changing_protected_content():
    d = _title_doc()
    rows = _rows(d)
    for i, row in enumerate(rows):
        row["host_paragraph_id"] = f"main:{i:06d}"
        row["story_paragraph_index"] = i
    edits = _title_plan(d, rows=rows)
    # A later table row marker can include an embedded bell in its reported
    # text while occupying one host unit; rebind it without stripping content.
    j = len(rows)
    pos = rows[-1]["range_end"]
    rows.append(
        dict(
            story_type="main",
            host_paragraph_index=j,
            story_paragraph_index=j,
            host_paragraph_id=f"main:{j:06d}",
            range_start=pos,
            range_end=pos + 1,
            is_table_row_end=True,
            is_in_table=True,
            raw_text="\r\x07",
        )
    )
    later = project_host_rows_after_title_blank_deletions(rows, edits)[-1]
    assert later["range_end"] == pos - 1 and later["range_start"] == pos - 2
    assert later["host_paragraph_index"] == later["story_paragraph_index"] == j - 2
    assert later["host_paragraph_id"] == f"main:{j - 2:06d}" and later["raw_text"] == "\r\x07"
    assert later["is_table_row_end"] is True


@pytest.mark.parametrize(
    "tamper",
    [
        {"_terminal_section_break": True},
        {"raw_text": "\r"},
        {"range_end": 999},
        {"story_type": "footer"},
        {"inline_picture_offsets": [0]},
    ],
)
def test_rebinding_refuses_changed_deleted_host_marker(tamper):
    d = _title_doc()
    rows = _rows(d)
    edits = _title_plan(d, rows=rows)
    rows[1].update(tamper)
    with pytest.raises(ValueError, match="WPS_TITLE_BLANK_HOST_MAPPING"):
        project_host_rows_after_title_blank_deletions(rows, edits)


def test_projection_rejects_malformed_order_identity_and_local_structure():
    d = _title_doc()
    edits = _title_plan(d)
    assert len(edits) == 2
    for bad in (
        tuple(reversed(edits)),
        (edits[0], edits[0]),
        (replace(edits[0], title_index=1),),
        (replace(edits[0], para_id="000000ff"),),
        (replace(edits[0], end=999),),
    ):
        with pytest.raises(ValueError, match="WPS_TITLE_BLANK_SOURCE_MAPPING"):
            project_body_after_title_blank_deletions(d, bad)
    clone = _project_into_clone(d, edits)
    clone.paragraphs[1].paragraph_format.space_after = Pt(17)
    with pytest.raises(ValueError, match="WPS_TITLE_BLANK_READBACK_MISMATCH"):
        verify_title_blank_only_projection(d, clone, edits)
    table = d.add_table(rows=1, cols=1)
    d.paragraphs[2]._p.addnext(table._tbl)
    with pytest.raises(ValueError, match="WPS_TITLE_BLANK_SOURCE_MAPPING"):
        project_body_after_title_blank_deletions(d, edits)


def test_two_short_titles_beside_one_blank_do_not_duplicate_edit_and_source_provenance_wins():
    d = _title_doc(("Lead", "", "Short one", "", "Short two", "", "Body"))
    found = _title_plan(d, title2_indexes=(4, 2, 2))
    assert [op.source_index for op in found] == [5, 3, 1]
    assert [op.title_index for op in found] == [4, 2, 2]
    # Numeric style NameLocal isn't proof ­— explicit authoritative role is.
    d.paragraphs[2].style = "Heading 2"
    assert [op.source_index for op in _title_plan(d, title2_indexes=(4,))] == [5, 3]


def test_title_delete_projection_matches_proven_49_paragraph_layout_shape():
    headings = {10, 21, 40}
    empty = {3, 6, 9, 11, 20, 22, 39, 41}
    d = _title_doc(tuple("" if i in empty else f"Original segment {i} 🟢" for i in range(49)))
    for i in empty:
        _marker_properties(d.paragraphs[i], language="zh-CN" if i not in (9, 11, 41) else None)
    for i in headings:
        d.paragraphs[i].paragraph_format.space_before = Pt(14)
        d.paragraphs[i].paragraph_format.space_after = Pt(14)
    edits = _title_plan(d, title2_indexes=headings)
    assert [op.source_index for op in edits] == [41, 39, 22, 20, 11, 9]
    remaining = _project_into_clone(d, edits)
    assert len(remaining.paragraphs) == 43
    assert [i for i, p in enumerate(remaining.paragraphs) if not p.text] == [3, 6]
    assert [
        i for i, p in enumerate(remaining.paragraphs) if p.paragraph_format.space_before == Pt(14)
    ] == [9, 18, 35]
    verify_title_blank_only_projection(d, remaining, edits)


def test_formatted_title_blank_receipt_allows_only_format_changes_in_surviving_rows():
    source = _title_doc()
    operations = _title_plan(source)
    observed = _project_into_clone(source, operations)
    observed.paragraphs[1].paragraph_format.space_after = Pt(14)
    expected = verify_formatted_title_blank_projection(source, observed, operations)
    assert expected.findall(qn("w:p"))[1].text == "正文小标题"
    assert remap_title_blank_source_indexes((0, 1, 2, 3, 4, 5), operations) == (0, 1, 2, 3)
    observed.paragraphs[1]._p.set(qn("w14:paraId"), "00000030")
    with pytest.raises(ValueError, match="READBACK_MISMATCH"):
        verify_formatted_title_blank_projection(source, observed, operations)
    observed.paragraphs[1]._p.set(qn("w14:paraId"), "00000003")
    observed.paragraphs[1].add_run("意外正文")
    with pytest.raises(ValueError, match="READBACK_MISMATCH"):
        verify_formatted_title_blank_projection(source, observed, operations)


@pytest.mark.parametrize("kind", ["bookmark", "commentRange", "field"])
def test_title_blank_inside_cross_paragraph_protected_range_is_omitted(kind):
    doc = _title_doc()
    if kind == "field":
        for index, state in ((0, "begin"), (2, "end")):
            element = OxmlElement("w:fldChar")
            element.set(qn("w:fldCharType"), state)
            doc.paragraphs[index].add_run()._r.append(element)
        # Protected closing-field title cannot authorize deleting either side.
        assert not _title_plan(doc)
        return
    left = OxmlElement("w:" + kind + "Start")
    right = OxmlElement("w:" + kind + "End")
    if kind == "bookmark":
        left.set(qn("w:name"), "SyntheticRange")
    for element in (left, right):
        element.set(qn("w:id"), "1")
    doc.paragraphs[0]._p.append(left)
    ahead = doc.paragraphs[2]._p
    # End the span on a separate body block only *after* the title. Both
    # physically adjacent blank candidates are inside the span.
    doc.paragraphs[4]._p.insert(0, right)
    assert ahead.getnext() is doc.paragraphs[3]._p
    assert not _title_plan(doc)
