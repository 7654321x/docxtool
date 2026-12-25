"""Preserve legacy Official append semantics alongside ordered Paper OOXML."""

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from docxtool.ooxml import replace_first_append, set_unique_ordered
from docxtool.document.engine import core, heading_body_split, paragraph_format, paragraph_styles


def _tags(parent):
    return [node.tag for node in parent]


def test_shared_legacy_replace_moves_only_first_match_to_end():
    paragraph = Document().add_paragraph()
    ppr = paragraph._element.get_or_add_pPr()
    for tag in ("w:keepNext", "w:ind", "w:keepNext", "w:spacing"):
        ppr.append(OxmlElement(tag))
    replacement = OxmlElement("w:keepNext")
    replacement.set(qn("w:val"), "0")
    original_second = ppr.findall(qn("w:keepNext"))[1]
    replace_first_append(ppr, qn("w:keepNext"), replacement)
    assert _tags(ppr) == [qn(x) for x in ("w:ind", "w:keepNext", "w:spacing", "w:keepNext")]
    assert ppr.findall(qn("w:keepNext"))[0] is original_second
    assert ppr.findall(qn("w:keepNext"))[1] is replacement


def test_legacy_facades_keep_same_append_and_noop_semantics():
    for module in (core, paragraph_format, paragraph_styles, heading_body_split):
        ppr = Document().add_paragraph()._element.get_or_add_pPr()
        before = OxmlElement("w:spacing")
        ppr.append(before)
        appended = OxmlElement("w:keepNext")
        module._set_unique(ppr, qn("w:keepNext"), appended)
        assert _tags(ppr) == [qn("w:spacing"), qn("w:keepNext")]
        replaced = OxmlElement("w:keepNext")
        module._set_unique(ppr, qn("w:keepNext"), replaced)
        assert _tags(ppr) == [qn("w:spacing"), qn("w:keepNext")]
        assert ppr[-1] is replaced


def test_paper_ordered_writer_keeps_order_and_removes_all_duplicates():
    ppr = Document().add_paragraph()._element.get_or_add_pPr()
    for tag in ("w:spacing", "w:keepNext", "w:keepNext"):
        ppr.append(OxmlElement(tag))
    insert = OxmlElement("w:keepNext")
    set_unique_ordered(ppr, qn("w:keepNext"), insert, ("keepNext", "spacing"))
    assert _tags(ppr) == [qn("w:keepNext"), qn("w:spacing")]
    assert ppr[0] is insert
