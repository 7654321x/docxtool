import base64
import copy
import logging
import tempfile
import unittest
import zipfile
from pathlib import Path

import pytest
from docx import Document
from docx.enum.section import WD_ORIENT, WD_SECTION
from docx.enum.text import WD_BREAK
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.shared import Cm
from docx.shared import Pt, RGBColor

from docxtool.document.engine import export_doc
from docxtool.document.engine.core import _normalize_signature_attachment_order
from docxtool.document.engine.signature_block import (
    normalize_signature_attachment_order,
    validate_signature_attachment_order,
)
from docxtool.document.importer import DocxImporter, ParagraphData, ParagraphFeatures
from docxtool.document.style_config import ExportError, PageSettings, StyleRule, logger
from docxtool.security.docx_integrity import validate_docx_integrity


def _rules():
    return [StyleRule.default_for_row(i) for i in range(10)]


def test_export_does_not_emit_per_paragraph_info(tmp_path: Path, caplog) -> None:
    source = tmp_path / "source.docx"
    output = tmp_path / "output.docx"
    document = Document()
    document.add_paragraph("第一段")
    document.add_paragraph("第二段")
    document.save(source)
    data = DocxImporter().load(str(source), _rules(), strict_preservation=False)
    caplog.clear()

    with caplog.at_level(logging.INFO, logger="docx_tool"):
        export_doc(data, _rules(), PageSettings(), str(output))

    info_messages = [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.INFO
    ]
    assert not any(message.startswith("[排版] #") for message in info_messages)
    assert not any(message.startswith("[段落") and "XML:" in message for message in info_messages)
    assert not any(message.startswith("[网格]") for message in info_messages)
    assert not any(message.startswith("[页面]") for message in info_messages)


def test_export_tail_order_crosses_ignorable_empty_paragraphs() -> None:
    def paragraph(text: str, type_id: str) -> ParagraphData:
        return ParagraphData(text, type_id, text, ParagraphFeatures())

    normalized = _normalize_signature_attachment_order([
        paragraph("测试单位", "sign_org"),
        paragraph("", "body"),
        paragraph("附件：1. 测试材料", "attachment_note"),
        paragraph("2. 补充材料", "attachment_note_item"),
        paragraph("", "body"),
        paragraph("2026年7月31日", "sign_date"),
    ])

    assert [item.type_id for item in normalized] == [
        "attachment_note", "attachment_note_item", "sign_org", "sign_date",
    ]


def test_signature_block_order_helpers_keep_core_facade_compatible() -> None:
    def paragraph(text: str, type_id: str) -> ParagraphData:
        return ParagraphData(text, type_id, text, ParagraphFeatures())

    items = [
        paragraph("测试单位", "sign_org"),
        paragraph("附件：1. 测试材料", "attachment_note"),
        paragraph("2026年7月31日", "sign_date"),
    ]

    direct = normalize_signature_attachment_order(items)
    facade = _normalize_signature_attachment_order(items)
    assert [item.type_id for item in direct] == ["attachment_note", "sign_org", "sign_date"]
    assert [item.type_id for item in facade] == [item.type_id for item in direct]


def test_signature_block_order_validation_rejects_separated_signature_pair() -> None:
    def paragraph(text: str, type_id: str) -> ParagraphData:
        return ParagraphData(text, type_id, text, ParagraphFeatures())

    items = [
        paragraph("测试单位", "sign_org"),
        paragraph("附件：1. 测试材料", "attachment_note"),
        paragraph("2026年7月31日", "sign_date"),
    ]

    with pytest.raises(ExportError):
        validate_signature_attachment_order(items)


def _body_order(path):
    doc = Document(path)
    order = []
    for child in doc._body._element.iterchildren():
        if child.tag == qn("w:p"):
            text = "".join(t.text or "" for t in child.findall(".//" + qn("w:t")))
            has_image = bool(child.findall(".//" + qn("a:blip")))
            if has_image:
                order.append(("image", ""))
            elif text:
                order.append(("paragraph", text))
        elif child.tag == qn("w:tbl"):
            text = "".join(t.text or "" for t in child.findall(".//" + qn("w:t")))
            order.append(("table", text))
    return order


def _document_xml_root(path):
    with zipfile.ZipFile(path) as zf:
        return zf.read("word/document.xml")


def _paragraph_xml_by_text(path, expected):
    doc = Document(path)
    return next(paragraph._p.xml for paragraph in doc.paragraphs if paragraph.text == expected)


def _paragraph_xml_without_spacing(path, expected):
    doc = Document(path)
    element = copy.deepcopy(next(p._p for p in doc.paragraphs if p.text == expected))
    p_pr = element.find(qn("w:pPr"))
    if p_pr is not None:
        spacing = p_pr.find(qn("w:spacing"))
        if spacing is not None:
            p_pr.remove(spacing)
        if len(p_pr) == 0:
            element.remove(p_pr)
    return element.xml


def _table_xml_without_added_paragraph_styles(table):
    element = copy.deepcopy(table._tbl)
    for paragraph in element.findall(".//" + qn("w:p")):
        p_pr = paragraph.find(qn("w:pPr"))
        if p_pr is None:
            continue
        p_style = p_pr.find(qn("w:pStyle"))
        if p_style is not None:
            p_pr.remove(p_style)
        if len(p_pr) == 0:
            paragraph.remove(p_pr)
    return element.xml


def _replace_document_xml(source, target, transform):
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "word/document.xml":
                data = transform(data.decode("utf-8")).encode("utf-8")
            dst.writestr(item, data)


def _inline_counts(path):
    from xml.etree import ElementTree as ET

    root = ET.fromstring(_document_xml_root(path))
    breaks = root.findall(".//" + qn("w:br"))
    page_breaks = [br for br in breaks if br.get(qn("w:type")) == "page"]
    line_breaks = [br for br in breaks if br.get(qn("w:type")) != "page"]
    tabs = root.findall(".//" + qn("w:tab"))
    rendered = root.findall(".//" + qn("w:lastRenderedPageBreak"))
    return {
        "line_breaks": len(line_breaks),
        "page_breaks": len(page_breaks),
        "rendered_page_breaks": len(rendered),
        "tabs": len(tabs),
    }


def _section_summary(path):
    from xml.etree import ElementTree as ET

    root = ET.fromstring(_document_xml_root(path))
    sections = root.findall(".//" + qn("w:sectPr"))
    summary = []
    for sect in sections:
        section_type = sect.find(qn("w:type"))
        page_size = sect.find(qn("w:pgSz"))
        margins = sect.find(qn("w:pgMar"))
        summary.append({
            "orient": page_size.get(qn("w:orient")) if page_size is not None else "",
            "type": section_type.get(qn("w:val")) if section_type is not None else "",
            "width": page_size.get(qn("w:w")) if page_size is not None else "",
            "height": page_size.get(qn("w:h")) if page_size is not None else "",
            "margin_top": margins.get(qn("w:top")) if margins is not None else "",
            "margin_bottom": margins.get(qn("w:bottom")) if margins is not None else "",
            "margin_left": margins.get(qn("w:left")) if margins is not None else "",
            "margin_right": margins.get(qn("w:right")) if margins is not None else "",
            "footer": margins.get(qn("w:footer")) if margins is not None else "",
            "grid_char_space": (
                sect.find(qn("w:docGrid")).get(qn("w:charSpace"))
                if sect.find(qn("w:docGrid")) is not None
                else ""
            ),
            "grid_chars": (
                sect.find(qn("w:docGrid")).get(qn("w:charsPerLine"))
                if sect.find(qn("w:docGrid")) is not None
                else ""
            ),
            "grid_lines": (
                sect.find(qn("w:docGrid")).get(qn("w:linesPerPage"))
                if sect.find(qn("w:docGrid")) is not None
                else ""
            ),
        })
    return summary


class BodyOrderExportTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(logger.setLevel, logger.level)
        logger.setLevel(logging.ERROR)

    def test_keeps_table_once_at_original_body_position(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "source.docx"
            output = tmp / "output.docx"

            doc = Document()
            doc.add_paragraph("before")
            table = doc.add_table(rows=1, cols=1)
            table.cell(0, 0).text = "cell"
            doc.add_paragraph("after")
            doc.save(source)

            data = DocxImporter().load(str(source), _rules(), strict_preservation=False)
            export_doc(data, _rules(), PageSettings(), str(output))

            self.assertEqual(
                _body_order(output),
                [("paragraph", "before"), ("table", "cell"), ("paragraph", "after")],
            )

    def test_preserves_external_hyperlink_relationship_in_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "source.docx"
            output = tmp / "output.docx"

            doc = Document()
            cell_para = doc.add_table(rows=1, cols=1).cell(0, 0).paragraphs[0]
            rid = cell_para.part.relate_to("https://example.com/table", RT.HYPERLINK, is_external=True)
            hyperlink = OxmlElement("w:hyperlink")
            hyperlink.set(qn("r:id"), rid)
            run = OxmlElement("w:r")
            text = OxmlElement("w:t")
            text.text = "link"
            run.append(text)
            hyperlink.append(run)
            cell_para._p.append(hyperlink)
            doc.save(source)

            data = DocxImporter().load(str(source), _rules())
            export_doc(data, _rules(), PageSettings(), str(output))

            exported = Document(output)
            link = exported.tables[0]._tbl.find(".//" + qn("w:hyperlink"))
            self.assertIsNotNone(link)
            exported_rel = exported.part.rels[link.get(qn("r:id"))]
            self.assertTrue(exported_rel.is_external)
            self.assertEqual(exported_rel.target_ref, "https://example.com/table")

    def test_removes_unsafe_external_table_relationship_without_dangling_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "source.docx"
            output = tmp / "output.docx"

            doc = Document()
            cell_para = doc.add_table(rows=1, cols=1).cell(0, 0).paragraphs[0]
            rid = cell_para.part.relate_to("file:///C:/private/document.docx", RT.HYPERLINK, is_external=True)
            hyperlink = OxmlElement("w:hyperlink")
            hyperlink.set(qn("r:id"), rid)
            run = OxmlElement("w:r")
            text = OxmlElement("w:t")
            text.text = "unsafe link"
            run.append(text)
            hyperlink.append(run)
            cell_para._p.append(hyperlink)
            doc.save(source)

            data = DocxImporter().load(str(source), _rules())
            stats = export_doc(data, _rules(), PageSettings(), str(output))

            exported = Document(output)
            link = exported.tables[0]._tbl.find(".//" + qn("w:hyperlink"))
            self.assertIsNotNone(link)
            self.assertIsNone(link.get(qn("r:id")))
            self.assertFalse(any(rel.is_external and rel.target_ref.startswith("file:") for rel in exported.part.rels.values()))
            self.assertTrue(stats["removed_external_relationships"])

    def test_preserves_table_and_following_caption_xml_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "source.docx"
            output = tmp / "output.docx"

            doc = Document()
            doc.add_paragraph("before")
            table = doc.add_table(rows=2, cols=2)
            table.autofit = False
            table.cell(0, 0).merge(table.cell(0, 1)).text = "完整表头"
            table.cell(1, 0).text = "数据A"
            table.cell(1, 1).text = "123"
            caption = doc.add_paragraph()
            caption.alignment = 2
            caption.paragraph_format.space_before = Pt(7)
            run = caption.add_run("表一完整数据表")
            run.bold = True
            run.font.size = Pt(10.5)
            run.font.color.rgb = RGBColor(12, 34, 56)
            doc.add_paragraph("after")
            doc.save(source)

            source_doc = Document(source)
            source_table_xml = _table_xml_without_added_paragraph_styles(source_doc.tables[0])
            source_caption_xml = _paragraph_xml_without_spacing(source, "表一完整数据表")

            data = DocxImporter().load(str(source), _rules())
            caption_data = next(item for item in data.paragraphs if item.type_id == "__object_caption__")
            self.assertEqual(caption_data.meta["paragraph_xml"].text, "表一完整数据表")
            export_doc(data, _rules(), PageSettings(), str(output))

            output_doc = Document(output)
            self.assertEqual(
                _table_xml_without_added_paragraph_styles(output_doc.tables[0]),
                source_table_xml,
            )
            source_default = next(style for style in source_doc.styles if style.element.get(qn("w:default")) == "1" and style.type == 1)
            output_cell_style = output_doc.tables[0].cell(0, 0).paragraphs[0].style
            self.assertNotEqual(output_cell_style.style_id, "DCT-Body")
            self.assertTrue(output_cell_style.style_id.startswith("DCT-Preserved-"))
            self.assertNotEqual(output_cell_style.name, "Normal")
            self.assertEqual(
                [style.style_id for style in output_doc.styles if style.name == "Normal"],
                ["Normal"],
            )
            self.assertEqual(output_doc.styles["Normal"].font.size.pt, 16.0)
            self.assertEqual(
                output_cell_style.element.rPr.xml if output_cell_style.element.rPr is not None else None,
                source_default.element.rPr.xml if source_default.element.rPr is not None else None,
            )
            self.assertEqual(
                output_cell_style.element.pPr.xml if output_cell_style.element.pPr is not None else None,
                source_default.element.pPr.xml if source_default.element.pPr is not None else None,
            )
            self.assertEqual(
                _paragraph_xml_without_spacing(output, "表一完整数据表"),
                source_caption_xml,
            )
            output_caption = next(p for p in output_doc.paragraphs if p.text == "表一完整数据表")
            spacing = output_caption._p.pPr.find(qn("w:spacing"))
            self.assertEqual(spacing.get(qn("w:before")), "0")
            self.assertEqual(spacing.get(qn("w:after")), "0")
            self.assertEqual(spacing.get(qn("w:beforeLines")), "0")
            self.assertEqual(spacing.get(qn("w:afterLines")), "0")

    def test_table_caption_keeps_inherited_source_font_when_normal_is_replaced(self):
        from docxtool.document.effective_format import resolve_effective_run_format

        with tempfile.TemporaryDirectory() as tmp:
            source, output = Path(tmp) / "in.docx", Path(tmp) / "out.docx"
            doc = Document()
            doc.styles["Normal"].font.name = "Calibri"
            doc.styles["Normal"].font.size = Pt(10.5)
            doc.add_paragraph("正文内容。")
            doc.add_table(rows=1, cols=1).cell(0, 0).text = "数据"
            doc.add_paragraph("表1 测试表")
            doc.save(source)
            data = DocxImporter().load(str(source), _rules())
            export_doc(data, _rules(), PageSettings(), str(output))
            caption = Document(output).paragraphs[-1]
            fmt = resolve_effective_run_format(caption.runs[0], caption)
            self.assertEqual((caption.text, fmt.ascii_font_name, fmt.font_size_pt), ("表1 测试表", "Calibri", 10.5))
            self.assertEqual(caption._p.xpath("./w:pPr/w:spacing/@w:before"), ["0"])

    def test_preserves_image_and_following_caption_xml_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "source.docx"
            output = tmp / "output.docx"
            image = tmp / "tiny.png"
            image.write_bytes(base64.b64decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII="
            ))

            doc = Document()
            image_paragraph = doc.add_paragraph()
            image_paragraph.alignment = 1
            image_paragraph.add_run().add_picture(str(image), width=Cm(3.21))
            caption = doc.add_paragraph("图2结构示意图")
            caption.paragraph_format.space_after = Pt(9)
            caption.runs[0].italic = True
            doc.save(source)

            source_doc = Document(source)
            source_extent = source_doc.paragraphs[0]._p.find(".//" + qn("wp:extent"))
            source_caption_xml = _paragraph_xml_without_spacing(source, "图2结构示意图")

            data = DocxImporter().load(str(source), _rules())
            export_doc(data, _rules(), PageSettings(), str(output))

            output_doc = Document(output)
            output_extent = output_doc.paragraphs[0]._p.find(".//" + qn("wp:extent"))
            self.assertEqual(dict(output_extent.attrib), dict(source_extent.attrib))
            self.assertEqual(
                _paragraph_xml_without_spacing(output, "图2结构示意图"),
                source_caption_xml,
            )

    def test_only_one_table_caption_is_protected(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "source.docx"
            output = tmp / "output.docx"

            doc = Document()
            doc.add_table(rows=1, cols=1).cell(0, 0).text = "数据"
            table_caption = doc.add_paragraph("表1 测试表")
            table_caption.runs[0].font.color.rgb = RGBColor(255, 0, 0)
            following = doc.add_paragraph("图2 这是普通正文")
            following.runs[0].font.color.rgb = RGBColor(0, 128, 0)
            doc.save(source)

            data = DocxImporter().load(str(source), _rules())
            captions = [item for item in data.paragraphs if item.type_id == "__object_caption__"]

            self.assertEqual(len(captions), 1)
            self.assertEqual(captions[0].meta["paragraph_xml"].text, "表1 测试表")
            following_data = next(item for item in data.paragraphs if item.text == "图2 这是普通正文")
            self.assertEqual(following_data.type_id, "body")

            export_doc(data, _rules(), PageSettings(), str(output))
            exported = Document(output)
            exported_caption = next(p for p in exported.paragraphs if p.text == "表1 测试表")
            exported_body = next(p for p in exported.paragraphs if p.text == "图2 这是普通正文")
            self.assertEqual(str(exported_caption.runs[0].font.color.rgb), "FF0000")
            self.assertEqual(exported_body.style.style_id, "DCT-Body")
            self.assertTrue(all(run.font.color.rgb is None for run in exported_body.runs))
            self.assertTrue(all(run.font.size.pt == 16 for run in exported_body.runs if run.text))

    def test_inline_image_with_text_does_not_protect_following_body(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "source.docx"
            output = tmp / "output.docx"
            image = tmp / "tiny.png"
            image.write_bytes(base64.b64decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII="
            ))

            doc = Document()
            mixed = doc.add_paragraph("图片前文字")
            mixed.add_run().add_picture(str(image), width=Cm(1))
            mixed.add_run("图片后文字")
            following = doc.add_paragraph("图2 这是普通正文")
            following.runs[0].font.size = Pt(48)
            following.runs[0].font.color.rgb = RGBColor(255, 0, 0)
            doc.save(source)

            data = DocxImporter().load(str(source), _rules(), strict_preservation=False)

            self.assertEqual(data.paragraphs[0].type_id, "__image__")
            following_data = next(item for item in data.paragraphs if item.text == "图2 这是普通正文")
            self.assertEqual(following_data.type_id, "body")

            export_doc(data, _rules(), PageSettings(), str(output))
            exported = Document(output)
            exported_body = next(p for p in exported.paragraphs if p.text == "图2 这是普通正文")
            self.assertEqual(exported_body.style.style_id, "DCT-Body")
            self.assertTrue(all(run.font.color.rgb is None for run in exported_body.runs))
            self.assertTrue(all(run.font.size.pt == 16 for run in exported_body.runs if run.text))

    def test_keeps_image_at_original_body_position(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "source.docx"
            output = tmp / "output.docx"
            image = tmp / "tiny.png"
            image.write_bytes(base64.b64decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII="
            ))

            doc = Document()
            doc.add_paragraph("before")
            doc.add_picture(str(image))
            doc.add_paragraph("after")
            doc.save(source)

            data = DocxImporter().load(str(source), _rules())
            export_doc(data, _rules(), PageSettings(), str(output))

            self.assertEqual(
                _body_order(output),
                [("paragraph", "before"), ("image", ""), ("paragraph", "after")],
            )

    def test_glossary_title_and_image_are_each_consumed_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "source.docx"
            output = tmp / "output.docx"
            image = tmp / "tiny.png"
            image.write_bytes(base64.b64decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII="
            ))

            doc = Document()
            doc.add_paragraph("排版说明")
            doc.add_paragraph("名词解释")
            doc.add_paragraph("术语说明")
            doc.add_picture(str(image))
            doc.add_paragraph("结束正文")
            doc.save(source)

            data = DocxImporter().load(str(source), _rules(), strict_preservation=False)
            glossary_title = next(item for item in data.paragraphs if item.text == "名词解释")
            glossary_title.type_id = "glossary_title"

            export_doc(data, _rules(), PageSettings(), str(output))

            self.assertEqual(
                _body_order(output),
                [
                    ("paragraph", "排版说明"),
                    ("paragraph", "名词解释"),
                    ("paragraph", "术语说明"),
                    ("image", ""),
                    ("paragraph", "结束正文"),
                ],
            )
            self.assertTrue(validate_docx_integrity(output).ok)

    def test_preserves_manual_page_breaks_line_breaks_and_tabs(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "source.docx"
            output = tmp / "output.docx"

            doc = Document()
            p = doc.add_paragraph()
            run = p.add_run("文本前")
            run.add_break(WD_BREAK.PAGE)
            p.add_run("文本后")
            doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
            p = doc.add_paragraph()
            run = p.add_run()
            run.add_break(WD_BREAK.PAGE)
            run.add_break(WD_BREAK.PAGE)
            p = doc.add_paragraph()
            run = p.add_run("第一行")
            run.add_break()
            p.add_run("第二行")
            p = doc.add_paragraph()
            run = p.add_run("甲")
            run.add_tab()
            p.add_run("乙")
            doc.save(source)

            data = DocxImporter().load(str(source), _rules())
            export_doc(data, _rules(), PageSettings(), str(output))

            counts = _inline_counts(output)
            self.assertEqual(counts["page_breaks"], 4)
            self.assertEqual(counts["line_breaks"], 1)
            self.assertEqual(counts["tabs"], 1)

    def test_removes_only_redundant_trailing_page_break_from_body_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "source.docx"
            output = tmp / "output.docx"

            doc = Document()
            doc.add_paragraph("测试材料")
            body = doc.add_paragraph()
            body.add_run("正文内容。")
            body.runs[0].add_break(WD_BREAK.PAGE)
            interrupted = doc.add_paragraph()
            interrupted.add_run("正文前半句，")
            interrupted.runs[0].add_break(WD_BREAK.PAGE)
            interrupted.add_run("正文后半句。")
            embedded = doc.add_paragraph()
            embedded.add_run("段内前")
            embedded.runs[0].add_break(WD_BREAK.PAGE)
            embedded.add_run("段内后")
            doc.add_paragraph("后续正文。")
            doc.save(source)

            data = DocxImporter().load(str(source), _rules(), strict_preservation=False)
            export_doc(data, _rules(), PageSettings(), str(output))

            rendered = Document(output)
            first = next(paragraph for paragraph in rendered.paragraphs if paragraph.text == "正文内容。")
            interrupted = next(paragraph for paragraph in rendered.paragraphs if paragraph.text == "正文前半句，正文后半句。")
            second = next(paragraph for paragraph in rendered.paragraphs if paragraph.text == "段内前段内后")
            first_breaks = first._p.findall(".//" + qn("w:br"))
            interrupted_breaks = interrupted._p.findall(".//" + qn("w:br"))
            second_breaks = second._p.findall(".//" + qn("w:br"))
            self.assertEqual(first_breaks, [])
            self.assertEqual(interrupted_breaks, [])
            self.assertEqual(len(second_breaks), 1)

    def test_last_rendered_page_break_is_not_rewritten_as_manual_break(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "source.docx"
            rendered_source = tmp / "rendered-source.docx"
            output = tmp / "output.docx"

            doc = Document()
            doc.add_paragraph("甲乙")
            doc.save(source)
            _replace_document_xml(
                source,
                rendered_source,
                lambda xml: xml.replace(
                    "<w:t>甲乙</w:t>",
                    "<w:t>甲</w:t><w:lastRenderedPageBreak/><w:t>乙</w:t>",
                ),
            )

            data = DocxImporter().load(str(rendered_source), _rules())
            export_doc(data, _rules(), PageSettings(), str(output))

            counts = _inline_counts(output)
            self.assertEqual(counts["page_breaks"], 0)
            self.assertEqual(counts["rendered_page_breaks"], 0)

    def test_preserves_multi_section_orientation_and_page_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "source.docx"
            output = tmp / "output.docx"

            doc = Document()
            doc.add_paragraph("纵向第一页")
            landscape = doc.add_section(WD_SECTION.NEW_PAGE)
            landscape.orientation = WD_ORIENT.LANDSCAPE
            landscape.page_width = Cm(29.7)
            landscape.page_height = Cm(21.0)
            doc.add_paragraph("横向页面")
            portrait = doc.add_section(WD_SECTION.NEW_PAGE)
            portrait.orientation = WD_ORIENT.PORTRAIT
            portrait.page_width = Cm(21.0)
            portrait.page_height = Cm(29.7)
            doc.add_paragraph("纵向末页")
            doc.save(source)

            data = DocxImporter().load(str(source), _rules())
            export_doc(data, _rules(), PageSettings(), str(output))

            sections = _section_summary(output)
            self.assertGreaterEqual(len(sections), 3)
            self.assertTrue(any(section["orient"] == "landscape" for section in sections), sections)
            self.assertGreaterEqual(len({(section["width"], section["height"]) for section in sections}), 2)
            portrait_sections = [section for section in sections if section["orient"] != "landscape"]
            landscape_sections = [section for section in sections if section["orient"] == "landscape"]
            for section in portrait_sections:
                self.assertEqual(
                    (
                        section["margin_top"],
                        section["margin_bottom"],
                        section["margin_left"],
                        section["margin_right"],
                        section["footer"],
                    ),
                    ("2098", "1984", "1588", "1474", "1418"),
                )
                self.assertEqual(section["grid_char_space"], "-842")
            for section in landscape_sections:
                self.assertEqual(
                    (
                        section["margin_top"],
                        section["margin_bottom"],
                        section["margin_left"],
                        section["margin_right"],
                        section["footer"],
                    ),
                    ("1588", "1474", "1984", "2098", "1418"),
                )
                self.assertEqual(section["grid_char_space"], "27765")
            self.assertTrue(
                all(section["grid_chars"] == "28" for section in sections), sections
            )
            self.assertTrue(
                all(section["grid_lines"] == "22" for section in sections), sections
            )


if __name__ == "__main__":
    unittest.main()
