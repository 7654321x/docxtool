from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree

from docxtool.document.engine.preservation import (
    append_body_element,
    remap_image_relationships,
    sanitize_relationship_xml,
    set_object_caption_zero_spacing,
)


class _ExternalRel:
    """测试用外部关系对象，只提供清理函数需要读取的字段。"""

    rId = "rId9"
    reltype = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
    target_ref = "file:///C:/secret/image.png"
    is_external = True


def test_sanitize_relationship_xml_removes_disallowed_external_reference() -> None:
    """禁止外部关系应从 XML 属性移除，并只记录脱敏目标。"""
    xml = (
        b'<w:p xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        b'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        b'r:id="rId9"><w:r><w:t>text</w:t></w:r></w:p>'
    )
    removed: list[dict] = []

    cleaned = sanitize_relationship_xml(xml, [_ExternalRel()], removed)

    assert b"rId9" not in cleaned
    assert removed == [
        {
            "allowed": False,
            "relationship_type": "image",
            "sanitized_target": "file://[redacted]",
            "scheme": "file",
            "reason_code": "EXTERNAL_RELATIONSHIP_TYPE_NOT_ALLOWED",
        }
    ]


def test_append_body_element_inserts_before_body_section_properties() -> None:
    """追加保留对象时应插在正文 sectPr 前，保持 Word body XML 合法。"""
    doc = Document()
    paragraph = OxmlElement("w:p")

    append_body_element(doc, paragraph)

    children = list(doc.element.body)
    assert children[-2] is paragraph
    assert children[-1].tag == qn("w:sectPr")


def test_remap_image_relationships_preserves_vml_imagedata_without_registered_prefix() -> None:
    """python-docx 未注册 v 前缀时，旧式 VML 图片关系仍必须复制到目标包。"""
    source = etree.fromstring(
        b'<w:p xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        b'xmlns:v="urn:schemas-microsoft-com:vml" '
        b'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        b'<w:r><w:pict><v:shape><v:imagedata r:id="rId7"/></v:shape></w:pict></w:r></w:p>'
    )

    class RelatedPart:
        blob = b"legacy-vml-image-bytes"

    class SourcePart:
        related_parts = {"rId7": RelatedPart()}

    class TargetPart:
        def __init__(self) -> None:
            self.blobs = []

        def get_or_add_image(self, stream):
            self.blobs.append(stream.read())
            return "rId2", object()

    target = TargetPart()
    remap_image_relationships(source, SourcePart(), target)

    imagedata = source.find(".//{urn:schemas-microsoft-com:vml}imagedata")
    assert imagedata is not None
    assert imagedata.get(qn("r:id")) == "rId2"
    assert target.blobs == [b"legacy-vml-image-bytes"]


def test_set_object_caption_zero_spacing_only_normalizes_spacing() -> None:
    """题注保留对象只归零段前段后，不删除原段落属性。"""
    paragraph = OxmlElement("w:p")
    p_pr = OxmlElement("w:pPr")
    keep_next = OxmlElement("w:keepNext")
    spacing = OxmlElement("w:spacing")
    spacing.set(qn("w:before"), "240")
    spacing.set(qn("w:after"), "120")
    spacing.set(qn("w:beforeAutospacing"), "1")
    p_pr.append(keep_next)
    p_pr.append(spacing)
    paragraph.append(p_pr)

    set_object_caption_zero_spacing(paragraph)

    assert p_pr.find(qn("w:keepNext")) is keep_next
    assert spacing.get(qn("w:before")) == "0"
    assert spacing.get(qn("w:after")) == "0"
    assert spacing.get(qn("w:beforeLines")) == "0"
    assert spacing.get(qn("w:afterLines")) == "0"
    assert spacing.get(qn("w:beforeAutospacing")) == "0"
    assert spacing.get(qn("w:afterAutospacing")) == "0"


def test_caption_resolves_source_document_default_theme_only_for_inherited_latin_slots():
    from copy import deepcopy
    from docxtool.document.effective_format import ParagraphFormatContext
    from docxtool.document.engine.special_items import _preserve_caption_latin_defaults

    doc = Document()
    p = doc.add_paragraph()
    inherited = p.add_run("2026")
    direct = p.add_run("ab")
    direct.font.name = "Courier New"
    p.add_run("注释")
    copied = deepcopy(p._p)
    fmt = ParagraphFormatContext(p)
    expected, origin = fmt.font_slot(inherited, "ascii")
    assert expected and origin == "doc_defaults"
    _preserve_caption_latin_defaults(p, copied)
    target = copied.findall(qn("w:r"))
    assert target[0].rPr.rFonts.get(qn("w:ascii")) == expected
    assert target[1].rPr.rFonts.get(qn("w:ascii")) == "Courier New"
    assert target[2].rPr is None and inherited._r.rPr is None
