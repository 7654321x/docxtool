"""Public official-document entry: preserve real structures, not only flattened text."""
from zipfile import ZipFile

import pytest
from docx import Document
from docx.opc.constants import CONTENT_TYPE as CT, RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree

from docxtool.application.official_document import format_official_document
from docxtool.document.configuration.validation import load_default_format_config


def _node(tag, text=None, **attributes):
    element = OxmlElement(tag)
    if text is not None:
        element.text = text
    for key, value in attributes.items():
        element.set(qn("w:" + key), value)
    return element


def semantic_document():
    doc = Document()
    for line in ("关于开展专项核查的通知", "各社区服务站：", "一、核查要求", "请按要求报送以下材料。"):
        doc.add_paragraph(line)
    paragraph = doc.add_paragraph("请复核A01")
    paragraph.add_run()._r.append(_node("w:noBreakHyphen"))
    paragraph.add_run("B02")._r.append(_node("w:sym", font="Wingdings", char="F0FC"))
    paragraph.add_run()._r.append(_node("w:fldChar", fldCharType="begin"))
    paragraph.add_run()._r.append(_node("w:instrText", " DATE "))
    paragraph.add_run()._r.append(_node("w:fldChar", fldCharType="separate"))
    paragraph.add_run("2026年12月14日")
    paragraph.add_run()._r.append(_node("w:fldChar", fldCharType="end"))
    paragraph.add_run("并按时报送。")
    formula = _node("m:oMath")
    math_run = _node("m:r")
    math_run.append(_node("m:t", "42+66=108"))
    formula.append(math_run)
    doc.add_paragraph("公式：")._p.append(formula)
    notes = _node("w:footnotes")
    for index, label in (("-1", "separator"), ("0", "continuationSeparator"), ("1", "normal")):
        note = _node("w:footnote", id=index, type=label)
        p, r = _node("w:p"), _node("w:r")
        if label == "normal":
            r.append(_node("w:footnoteRef"))
            r.append(_node("w:t", "补充说明"))
        else:
            r.append(_node("w:" + label))
        p.append(r)
        note.append(p)
        notes.append(note)
    part = Part(PackURI("/word/footnotes.xml"), CT.WML_FOOTNOTES, etree.tostring(notes), doc.part.package)
    doc.part.relate_to(part, RT.FOOTNOTES)
    doc.add_paragraph("第一项资料。").add_run()._r.append(_node("w:footnoteReference", id="1"))
    link = _node("w:hyperlink")
    link.set(qn("r:id"), doc.part.relate_to("https://example.com/notice", RT.HYPERLINK, is_external=True))
    p = doc.add_paragraph("请核对")
    link.append(p.add_run("链接说明")._r)
    p._p.append(link)
    p.add_run("。")
    doc.add_paragraph("后续正文A123。")
    return doc


def _check_semantics(doc):
    p = doc.paragraphs
    assert p[4].text == "请复核A01-B022026年12月14日并按时报送。"
    assert p[4]._p.xpath(".//w:sym/@w:char") == ["F0FC"]
    assert p[4]._p.xpath(".//w:noBreakHyphen")
    assert p[4]._p.xpath(".//w:fldChar/@w:fldCharType") == ["begin", "separate", "end"]
    assert p[4]._p.xpath(".//w:instrText/text()") == [" DATE "]
    assert p[5]._p.find(".//" + qn("m:t")).text == "42+66=108"
    assert p[6]._p.xpath(".//w:footnoteReference/@w:id") == ["1"]
    rid, = p[7]._p.xpath(".//w:hyperlink/@r:id")
    assert doc.part.rels[rid].target_ref == "https://example.com/notice"
    assert p[7].text == "请核对链接说明。"
    assert p[8].text == "后续正文A123。"


@pytest.mark.parametrize("strategy", ["structural", "strict"])
def test_semantic_blocks_survive_official_export_and_reopen(tmp_path, strategy):
    doc = semantic_document()
    sdt, content = _node("w:sdt"), _node("w:sdtContent")
    sdt.append(_node("w:sdtPr"))
    content.append(doc.add_paragraph("此项经费预算不得超过200万元。")._p)
    sdt.append(content)
    doc.paragraphs[7]._p.addnext(sdt)
    p = doc.add_paragraph("实际建筑面积100m")
    p.add_run("2").font.superscript = True
    p.add_run("，CO")
    p.add_run("2").font.subscript = True
    p.add_run("统计值为2。")
    source, target = tmp_path / "in.docx", tmp_path / "out.docx"
    doc.save(source)
    original = source.read_bytes()
    format_official_document(source, target, format_config=load_default_format_config(), processing_strategy=strategy)
    assert source.read_bytes() == original
    result = Document(target)
    _check_semantics(result)
    assert result.paragraphs[7]._p.getnext().tag == qn("w:sdt")
    assert result._element.xpath("//w:sdtContent//w:t/text()") == ["此项经费预算不得超过200万元。"]
    assert result.paragraphs[9].text == p.text
    assert [r.text for r in result.paragraphs[9].runs if r.font.superscript] == ["2"]
    assert [r.text for r in result.paragraphs[9].runs if r.font.subscript] == ["2"]
    with ZipFile(target) as package:
        notes = etree.fromstring(package.read("word/footnotes.xml"))
        assert notes.find(".//" + qn("w:t")).text == "补充说明"
