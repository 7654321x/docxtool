"""WPS in-place attachment title positioning; these plans are not a live page measurement."""

from base64 import b64decode
from io import BytesIO

import pytest
from docx import Document
from docx.enum.text import WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

from apps.wps.control.format_current_document import format_current_document
from apps.wps.control.native_format_plan import (
    NativeFormatPlanError, build_native_format_plan, verify_protected_attachment_breaks,
)
from docxtool.wps_server.format_config import load_active_format_profile
from tests.wps.test_wps_attachment_page_mark import _FIRST, _HEAD, _SECOND, _TAIL, _format, _sample
from tests.wps.test_wps_native_format_plan import _host, _render


@pytest.mark.parametrize("count", [0, 1, 2, 3])
def test_title_spacing_wins_and_blank_rows_have_minimum_height_without_losing_table(tmp_path, count):
    # Match the reported second attachment: an extra physical blank before
    # its title and an editable 2x2 table immediately after that title.
    texts = _HEAD + _TAIL + _FIRST + ("", _SECOND[0]) + ("",) * count + _SECOND[1:2]
    cells = ("item", "result", "check", "pending")

    def add_table(doc):
        doc.styles["Normal"].paragraph_format.first_line_indent = Pt(42.5)
        for i in [9, 13 + count]:
            old_title = doc.paragraphs[i].paragraph_format
            old_title.left_indent = Pt(12)
            old_title.first_line_indent = Pt(-9)
            old_title.right_indent = Pt(14)
        for i in range(12, 14 + count):
            original = doc.paragraphs[i].paragraph_format
            original.space_before = Pt(10 + i)
            original.space_after = Pt(40 - i)
            original.line_spacing = Pt(36)
        table = doc.add_table(2, 2)
        for i, value in enumerate(cells):
            table.cell(*divmod(i, 2)).text = value

    src, out, stats, ctx = _render(tmp_path, texts, selected=None, strict=True, edit=add_table)
    snapshot = ctx["host_snapshot"]["paragraphs"]
    for value in cells:
        start = snapshot[-1]["range_end"]
        snapshot.append(dict(snapshot[0], host_paragraph_index=len(snapshot), raw_text=value,
                             is_in_table=True, range_start=start, range_end=start + len(value) + 2))
    plan = build_native_format_plan(src, out, stats, **ctx, enable_verified_page_boxes=True, enable_native_grid=True)
    rows = {r["source_index"]: r for r in plan["paragraphs"]}
    doc = Document(out)
    assert tuple(p.text for p in doc.paragraphs) == texts
    assert tuple(c.text for row in doc.tables[0].rows for c in row.cells) == cells
    assert [i for i, r in rows.items() if r["style_id"] == "DCT-AttachmentTitle"] == [9, 13 + count]
    assert not rows[11]["format"]["DisableLineHeightGrid"]  # unrelated blank before the marker
    for marker, title in [(8, 9), (12, 13 + count)]:
        mark, head = rows[marker]["format"], rows[title]["format"]
        assert mark["PageBreakBefore"] and mark["LineSpacing"] == 28
        assert mark["LineUnitAfter"] == mark["SpaceAfter"] == 0
        assert (head["Alignment"], head["LineSpacingRule"], head["LineSpacing"]) == (1, 4, 28)
        assert head["LineUnitBefore"] == head["LineUnitAfter"] == 1
        assert head["DisableLineHeightGrid"] is False
        for key in ("FirstLineIndent", "LeftIndent", "RightIndent"):
            assert head[key] == head["CharacterUnit" + key] == 0
        for i in range(marker + 1, title):
            fmt = rows[i]["format"]
            assert fmt["LineUnitBefore"] == fmt["LineUnitAfter"] == fmt["SpaceAfter"] == fmt["SpaceBefore"] == 0
            assert fmt["DisableLineHeightGrid"] and fmt["KeepWithNext"] and fmt["LineSpacingRule"] == 4
            assert fmt["LineSpacing"] == 1


@pytest.mark.parametrize("before,after", [(0, 0), (2, 1), (1, 1.5)])
@pytest.mark.parametrize("gap", [(), ("",)])
def test_custom_gap_remains_user_owned(tmp_path, before, after, gap):
    profile = load_active_format_profile()["format_config"]
    profile["styles"][19].update(spacing_after=after)
    profile["styles"][20].update(spacing_before=before, spacing_after=0.5)
    _, _, rows = _format(tmp_path, _sample(_HEAD + _TAIL + _FIRST[:1] + gap + _FIRST[1:]), profile)
    assert rows[8]["format"]["LineUnitAfter"] == after
    title = rows[9 + len(gap)]["format"]
    assert (title["LineUnitBefore"], title["LineUnitAfter"]) == (before, 0.5)
    if gap:
        assert rows[9]["style_id"] != "DCT-AttachmentTitle"
        assert rows[9]["format"]["LineSpacing"] == 1


@pytest.mark.parametrize("height,expected_grid", [(26, True), (30.5, False)])
def test_title_uses_actual_profile_including_zero_and_independent_leading(tmp_path, height, expected_grid):
    profile = load_active_format_profile()["format_config"]
    profile["page"].update(line_spacing_pt=26)
    profile["styles"][20].update(spacing_before=0, spacing_after=0, indent=1.5, left_indent=2,
                                 right_indent=0.5, line_spacing_pt=height, align="右对齐")
    _, _, rows = _format(tmp_path, _sample(_HEAD + _TAIL + _FIRST[:1] + ("",) + _FIRST[1:]), profile)
    title = rows[10]["format"]
    assert (title["LineUnitBefore"], title["LineUnitAfter"], title["SpaceBefore"], title["SpaceAfter"]) == (0, 0, 0, 0)
    assert (title["CharacterUnitFirstLineIndent"], title["CharacterUnitLeftIndent"],
            title["CharacterUnitRightIndent"]) == (1.5, 2, 0.5)
    assert (title["Alignment"], title["LineSpacingRule"], title["LineSpacing"]) == (2, 4, height)
    assert title["DisableLineHeightGrid"] is not expected_grid


def test_missing_title_spacing_uses_its_own_default_not_body_spacing(tmp_path):
    profile = load_active_format_profile()["format_config"]
    profile["page"].update(space_before_line=2, space_after_line=3)
    del profile["styles"][20]["spacing_before"]
    del profile["styles"][20]["spacing_after"]
    _, _, rows = _format(tmp_path, _sample(_HEAD + _TAIL + _FIRST), profile)
    title = rows[9]["format"]
    assert (title["LineUnitBefore"], title["LineUnitAfter"]) == (1, 1)


@pytest.mark.parametrize("case", ["field", "bookmark", "image", "manual", "break-before", "title-break", "section"])
def test_nontrivial_separators_are_not_compressed(tmp_path, case):
    doc = _sample(_HEAD + _TAIL + _FIRST[:1] + ("",) + _FIRST[1:])
    blank = doc.paragraphs[9]
    if case == "field":
        field = OxmlElement("w:fldSimple")
        field.set(qn("w:instr"), "PAGE")
        blank._p.append(field)
    elif case == "bookmark":
        start, end = OxmlElement("w:bookmarkStart"), OxmlElement("w:bookmarkEnd")
        start.set(qn("w:name"), "anchor")
        for tag in [start, end]:
            tag.set(qn("w:id"), "1")
            blank._p.append(tag)
    elif case == "image":
        png = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAA"
                        "DUlEQVR42mP8z8DwHwAFgAI/ScLbtAAAAABJRU5ErkJggg==")
        blank.add_run().add_picture(BytesIO(png))
    elif case == "manual":
        blank.add_run().add_break(WD_BREAK.PAGE)
    elif case == "section":
        blank._p.get_or_add_pPr().append(OxmlElement("w:sectPr"))
    else:
        doc.paragraphs[10 if case == "title-break" else 9].paragraph_format.page_break_before = True

    # This only checks spacing eligibility. Existing NativePlan protections
    # for fields, user bookmarks, manual breaks and sections must still apply.
    _, out, _ = _format(tmp_path, doc, plan=False)
    assert out.paragraphs[8].paragraph_format.space_after == Pt(28)
    if case in {"break-before", "title-break"}:
        assert out.paragraphs[10 if case == "title-break" else 9].paragraph_format.page_break_before
    if case == "manual":
        assert len(out._element.xpath(".//w:br[@w:type='page']")) == 1
    if case == "section":
        assert len(out.sections) == 2
    if case == "image":
        assert len(out.inline_shapes) == 1 and out.paragraphs[9]._p.xpath(".//wp:inline")
    if case == "field":
        _, preserved, rows = _format(tmp_path, doc)
        assert preserved.paragraphs[9]._p.xpath(".//w:fldSimple/@w:instr") == ["PAGE"]
        assert 9 not in rows and 8 in rows and 10 in rows
    if case == "manual":
        _, preserved, rows = _format(tmp_path, doc)
        assert preserved.paragraphs[9]._p.xpath("./w:r/w:br[@w:type='page']")
        assert 9 not in rows and 8 in rows and 10 in rows
    if case == "bookmark":
        _, preserved, rows = _format(tmp_path, doc)
        assert 9 not in rows and 8 in rows and 10 in rows
        assert preserved.paragraphs[9]._p.xpath("./w:bookmarkStart/@w:name") == ["anchor"]
        assert preserved.paragraphs[9]._p.xpath("./w:bookmarkEnd/@w:id") == ["1"]
        assert preserved.paragraphs[8].paragraph_format.space_after == Pt(28)
        moved = Document(tmp_path / "original.docx")
        moved.paragraphs[10]._p.append(moved.paragraphs[9]._p.xpath("./w:bookmarkEnd")[0])
        with pytest.raises(NativeFormatPlanError, match="PROTECTED_RANGE"):
            verify_protected_attachment_breaks(doc, moved, (), preserve_body_objects=True)


@pytest.mark.parametrize("content", [" ", "\u3000", "  \u3000 "])
def test_plain_spaces_stay_in_place_but_only_use_the_intended_gap(tmp_path, content):
    texts = _HEAD + _TAIL + _FIRST[:1] + (content,) + _FIRST[1:]
    _, output, rows = _format(tmp_path, _sample(texts))
    assert output.paragraphs[9].text == content
    assert rows[8]["format"]["SpaceAfter"] == 0
    assert rows[10]["format"]["LineUnitBefore"] == 1
    assert rows[9]["format"]["LineSpacing"] == 1
    assert rows[9]["format"]["DisableLineHeightGrid"]


@pytest.mark.parametrize("count", [0, 1, 2])
@pytest.mark.parametrize("page_number", [False, True])
def test_reformat_a_previously_misstyled_empty_title_does_not_accumulate_spacing(tmp_path, count, page_number):
    texts = _HEAD + _TAIL + _FIRST + _SECOND[:1] + ("",) * count + _SECOND[1:]
    profile = load_active_format_profile()["format_config"]
    profile["page_number"]["enabled"] = page_number
    _, previous, _ = _format(tmp_path, _sample(texts), profile)
    for i in range(12, 12 + count):
        blank = previous.paragraphs[i]
        blank.style = previous.paragraphs[9].style
        blank.paragraph_format.space_before = Pt(28)
        blank.paragraph_format.space_after = Pt(28)
    # The generated reference DOCX uses footer XML unlike a native WPS
    # snapshot. For that fixture compare Engine paragraph XML, not its ability
    # to act as a live Writer footer. Exercise repeat plans without page boxes.
    _, corrected, once = _format(tmp_path, previous, profile, plan=not page_number)
    _, repeated, twice = _format(tmp_path, corrected, profile, plan=not page_number)
    assert len(repeated.paragraphs[11]._p.xpath("./w:pPr/w:pageBreakBefore")) == 1
    for i in range(11, 13 + count):
        assert corrected.paragraphs[i]._p.pPr.xml == repeated.paragraphs[i]._p.pPr.xml
    assert repeated.paragraphs[12 + count].paragraph_format.space_before == Pt(28)
    if page_number:
        return
    for i in range(11, 13 + count):
        assert twice[i]["format"] == once[i]["format"]
        assert twice[i]["style_id"] == once[i]["style_id"]
        assert (twice[i]["style_id"] == "DCT-AttachmentTitle") == (i == 12 + count)
    assert twice[11]["format"]["PageBreakBefore"] is True
    assert twice[12 + count]["format"]["LineUnitBefore"] == 1
    assert sum(twice[i]["format"]["LineSpacing"] for i in range(12, 12 + count)) == count


@pytest.mark.parametrize("selection", [[8, 9, 10, 11], [8, 10], [1]])
def test_gap_budget_does_not_cross_unselected_paragraphs(tmp_path, selection):
    texts = _HEAD + _TAIL + _FIRST[:1] + ("",) + _FIRST[1:]
    # Seed the managed styles as required by the real partial-scope contract.
    _, doc, _ = _format(tmp_path, _sample(texts))
    doc.paragraphs[9].paragraph_format.space_before = Pt(6)
    src, out = tmp_path / "scoped.docx", tmp_path / "scoped-rendered.docx"
    doc.save(src)
    snap = _host(texts)
    result = format_current_document(
        str(src), str(out), operation_id="scope", log_dir=tmp_path, request_id="test-attachment-scope",
        host_snapshot=snap, selected_host_paragraph_indexes=selection, capture_native_provenance=True,
        strict_source_trial=True, recognition_relay=lambda data, _kind: data,
    )
    plan = build_native_format_plan(
        src, out, result.export_stats, host_snapshot=snap, document_identity=snap["document_identity"],
        document_revision="flat-opc-revision", host_generation=1, selected_host_paragraph_indexes=selection,
    )
    assert [r["source_index"] for r in plan["paragraphs"]] == selection
    assert Document(out).paragraphs[9].paragraph_format.space_before == Pt(0 if 9 in selection else 6)
