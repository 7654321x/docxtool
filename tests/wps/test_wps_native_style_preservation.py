"""Style ID aliases may change only the names of the physical references."""

from copy import deepcopy
from io import BytesIO

import pytest
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from apps.wps.control.native_format_plan import _fingerprint, _part_signature, _style_map
from apps.wps.control.native_style_preservation import equivalent_wps_style_renumbering, protected_style_roots


@pytest.mark.parametrize("scenario", ["renumbered", "ancestor_changed", "style_changed", "table_changed",
                                     "text_changed", "missing", "duplicate", "wrong_type", "defaults_changed"])
def test_protected_table_reindex_requires_unchanged_layout_and_the_entire_style_graph(scenario):
    source = Document()
    base = source.styles.add_style("Exact prior table base", WD_STYLE_TYPE.TABLE)
    base._element.set(qn("w:styleId"), "20")
    style = source.styles.add_style("Exact prior table style", WD_STYLE_TYPE.TABLE)
    style._element.set(qn("w:styleId"), "21")
    style.base_style = base
    table = source.add_table(rows=1, cols=1)
    table.style = style
    table.cell(0, 0).text = "protected content"
    assert set(protected_style_roots(table._tbl, source)) == {"21", "Normal"}
    stream = BytesIO()
    source.save(stream)
    live = Document(BytesIO(stream.getvalue()))
    a, b = _style_map(source), _style_map(live)
    for old, new in (("20", "35"), ("21", "36")):
        b[old].set(qn("w:styleId"), new)
    b["21"].find(qn("w:basedOn")).set(qn("w:val"), "35")
    alias = live.tables[0]._tbl.find(qn("w:tblPr") + "/" + qn("w:tblStyle"))
    alias.set(qn("w:val"), "36")
    if scenario == "ancestor_changed":
        b["20"].append(OxmlElement("w:tblPr"))
    elif scenario == "style_changed":
        b["21"].append(OxmlElement("w:tblPr"))
    elif scenario == "table_changed":
        live.tables[0]._tbl.tblPr.append(OxmlElement("w:tblCaption"))
    elif scenario == "text_changed":
        live.tables[0].cell(0, 0).paragraphs[0].runs[0].text = "different"
    elif scenario == "missing":
        alias.set(qn("w:val"), "98")
    elif scenario == "duplicate":
        duplicate = deepcopy(b["21"])
        duplicate.set(qn("w:styleId"), "96")
        live.styles.element.append(duplicate)
    elif scenario == "wrong_type":
        b["21"].set(qn("w:type"), "paragraph")
    elif scenario == "defaults_changed":
        live.styles.element.find(qn("w:docDefaults")).append(OxmlElement("w:pPrDefault"))
    assert equivalent_wps_style_renumbering(
        table._tbl, live.tables[0]._tbl, source, live, a, _style_map(live), _fingerprint,
        part_signature=_part_signature,
    ) is (scenario == "renumbered")

@pytest.mark.parametrize("scenario", [
    "exact", "direct_reference", "different_number_format", "different_concrete_id",
    "different_numbered_ancestor", "duplicate_numbered_style", "different_character_link", "extra_relationship",
])
def test_footer_alias_proves_numbering_level_reference_with_same_style_bijection(scenario):
    source = Document()
    base = source.styles.add_style("Unchanged numbered-base style", WD_STYLE_TYPE.PARAGRAPH)
    base._element.set(qn("w:styleId"), "17")
    numbered = source.styles.add_style("Unchanged numbered style", WD_STYLE_TYPE.PARAGRAPH)
    numbered._element.set(qn("w:styleId"), "19")
    numbered.base_style = base
    footer_style = source.styles.add_style("Protected footer paragraphs", WD_STYLE_TYPE.PARAGRAPH)
    footer_style._element.set(qn("w:styleId"), "5")
    footer_chars = source.styles.add_style("Protected footer link", WD_STYLE_TYPE.CHARACTER)
    footer_chars._element.set(qn("w:styleId"), "15")
    for a, b in ((footer_style, footer_chars), (footer_chars, footer_style)):
        link = OxmlElement("w:link")
        link.set(qn("w:val"), b.style_id)
        a._element.append(link)
    footer = source.sections[0].footer
    footer.paragraphs[0].style = footer_style
    footer.paragraphs[0].add_run("Protected footer text")
    original_numbering = source.part.numbering_part.element
    concrete = original_numbering.findall(qn("w:num"))[0]
    abstract_id = concrete.find(qn("w:abstractNumId")).get(qn("w:val"))
    abstract = next(n for n in original_numbering.findall(qn("w:abstractNum"))
                    if n.get(qn("w:abstractNumId")) == abstract_id)
    original_numbering[:] = [abstract, concrete]
    level = abstract.find(qn("w:lvl"))
    pstyle = level.find(qn("w:pStyle"))
    if pstyle is None:
        pstyle = OxmlElement("w:pStyle")
        level.insert(2, pstyle)
    pstyle.set(qn("w:val"), "19")
    if scenario == "direct_reference":
        original_numbering.append(deepcopy(pstyle))

    stream = BytesIO()
    source.save(stream)
    live = Document(BytesIO(stream.getvalue()))
    old, new = _style_map(source), _style_map(live)
    for src, dest in (("5", "8"), ("15", "18"), ("17", "20"), ("19", "22")):
        new[src].set(qn("w:styleId"), dest)
    new["5"].find(qn("w:link")).set(qn("w:val"), "18")
    new["15"].find(qn("w:link")).set(qn("w:val"), "8")
    new["19"].find(qn("w:basedOn")).set(qn("w:val"), "20")
    live_footer = live.sections[0].footer
    live_footer.paragraphs[0]._p.pPr.pStyle.set(qn("w:val"), "8")
    actual_numbering = live.part.numbering_part.element
    actual_level = actual_numbering.find(qn("w:abstractNum")).find(qn("w:lvl"))
    actual_level.find(qn("w:pStyle")).set(qn("w:val"), "22")
    if scenario == "direct_reference":
        actual_numbering.find(qn("w:pStyle")).set(qn("w:val"), "22")
    elif scenario == "different_number_format":
        num_fmt = actual_level.find(qn("w:numFmt"))
        num_fmt.set(qn("w:val"), "upperRoman" if num_fmt.get(qn("w:val")) != "upperRoman" else "lowerLetter")
    elif scenario == "different_concrete_id":
        actual_numbering.find(qn("w:num")).set(qn("w:numId"), "83")
    elif scenario == "different_numbered_ancestor":
        new["17"].append(OxmlElement("w:pPr"))
    elif scenario == "duplicate_numbered_style":
        dupe = deepcopy(new["19"])
        dupe.set(qn("w:styleId"), "81")
        live.styles.element.append(dupe)
    elif scenario == "different_character_link":
        new["15"].find(qn("w:link")).set(qn("w:val"), "22")
    elif scenario == "extra_relationship":
        live.part.numbering_part.relate_to(live.part._styles_part, RT.STYLES)

    assert equivalent_wps_style_renumbering(
        footer._element, live_footer._element, source, live, old, _style_map(live), _fingerprint,
        source_part=footer.part, actual_part=live_footer.part, part_signature=_part_signature,
    ) is (scenario == "exact")

@pytest.mark.parametrize("fault", ["none", "margin", "type", "style", "ancestor", "cell", "extra", "engine"])
def test_live_table_preserves_simultaneous_style_alias_and_exact_inherited_row_margins(fault):
    from apps.wps.control.native_format_plan import NativeFormatPlanError, _body_topology

    source = Document()
    base = source.styles.add_style("Bound numeric table ancestor", WD_STYLE_TYPE.TABLE)
    base._element.set(qn("w:styleId"), "17")
    style = source.styles.add_style("Bound numeric table", WD_STYLE_TYPE.TABLE)
    style._element.set(qn("w:styleId"), "21")
    style.base_style = base
    table = source.add_table(rows=1, cols=1)
    table.style = style
    table.cell(0, 0).text = "same"
    margin = OxmlElement("w:tblCellMar")
    for side, width in (("top", "0"), ("left", "108"), ("bottom", "0"), ("right", "108")):
        el = OxmlElement("w:" + side)
        el.set(qn("w:w"), width)
        el.set(qn("w:type"), "dxa")
        margin.append(el)
    table._tbl.tblPr.append(margin)
    buf = BytesIO()
    source.save(buf)
    live = Document(buf)
    actual = live.tables[0]
    styles = _style_map(live)
    styles["21"].set(qn("w:styleId"), "36")
    actual._tbl.tblPr.find(qn("w:tblStyle")).set(qn("w:val"), "36")
    row_override = OxmlElement("w:tblPrEx")
    actual.rows[0]._tr.insert(0, row_override)
    row_override.append(deepcopy(margin))
    if fault == "margin":
        row_override[0][1].set(qn("w:w"), "109")
    elif fault == "type":
        row_override[0][1].set(qn("w:type"), "pct")
    elif fault in ("style", "ancestor"):
        styles["21" if fault == "style" else "17"].append(OxmlElement("w:tblPr"))
    elif fault == "cell":
        actual.cell(0, 0).text = "lost a word"
    elif fault == "extra":
        row_override.append(OxmlElement("w:shd"))
    args = source, live, _style_map(source), _style_map(live)
    old = actual._tbl.xml
    if fault == "none":
        _body_topology(*args, live_wps=True)
    else:
        with pytest.raises(NativeFormatPlanError):
            _body_topology(*args, live_wps=fault != "engine")
    assert actual._tbl.xml == old
