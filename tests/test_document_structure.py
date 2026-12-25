from copy import deepcopy

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
import pytest

from docxtool.document.engine.document_structure import (
    BOUNDARY_RULES,
    ElementKind,
    StructureNodeKind,
    analyze_document_structure,
    structure_statistics,
)
from docxtool.document.importer import (
    DocumentData,
    InlineToken,
    ParagraphData,
    ParagraphFeatures,
)


def paragraph(text, type_id, *, tokens=(), meta=None):
    return ParagraphData(
        text,
        type_id,
        text,
        ParagraphFeatures(text=text),
        meta or {},
        list(tokens),
    )


def section_break(section_type=None):
    value = OxmlElement("w:sectPr")
    if section_type is not None:
        kind = OxmlElement("w:type")
        kind.set(qn("w:val"), section_type)
        value.append(kind)
    return value


def letterhead(style_id):
    document = Document()
    style = document.styles.add_style(style_id, 1)
    style.style_id = style_id
    value = document.add_paragraph("版头", style=style)
    return paragraph("", "__letterhead__", meta={"paragraph_xml": value})


def complete_data():
    page = [InlineToken("page_break")]
    return DocumentData(paragraphs=[
        letterhead("DCT-LetterheadMark"),
        letterhead("DCT-DocumentNumber"),
        letterhead("DCT-SignerLine"),
        letterhead("DCT-LetterheadSeparator"),
        paragraph("关于测试工作的通知", "title"),
        paragraph("测试机关", "author_line"),
        paragraph("2026年7月17日", "date_line"),
        paragraph("内江会议中心", "location_line"),
        paragraph("一、一级标题", "heading1"),
        paragraph("（一）二级标题", "heading2"),
        paragraph("1.三级标题", "heading3"),
        paragraph("（1）四级标题", "heading4"),
        paragraph("一是列表内容", "list"),
        paragraph("引用内容", "quote"),
        paragraph("正文中的2025年10月15日不是落款。", "body"),
        paragraph("", "__table__"),
        paragraph("", "__image__"),
        paragraph("图1 测试图片", "__object_caption__"),
        paragraph("附件：1. 测试清单", "attachment_note"),
        paragraph("2. 测试表格", "attachment_note_item"),
        paragraph("测试市人民政府", "sign_org"),
        paragraph("2026年7月17日", "sign_date"),
        paragraph("（此件公开发布）", "note"),
        paragraph("附件1", "attachment_page_mark", tokens=page),
        paragraph("附件一标题", "attachment_title"),
        paragraph("附件一正文", "attachment_body"),
        paragraph("附件2", "attachment_page_mark", tokens=page),
        paragraph("附件二正文", "attachment_body"),
    ])


def tree_indexes(node):
    result = list(node.element_indexes)
    for child in node.children:
        result.extend(tree_indexes(child))
    return result


def test_complete_standard_structure_and_boundaries():
    structure = analyze_document_structure(complete_data())

    assert structure.front_matter is not None
    assert [item.kind for item in structure.front_matter.elements] == [
        ElementKind.LETTERHEAD_MARK,
        ElementKind.DOCUMENT_NUMBER,
        ElementKind.SIGNER,
        ElementKind.LETTERHEAD_SEPARATOR,
    ]
    assert structure.title is not None
    assert len(structure.title.title_elements) == 1
    assert len(structure.title.metadata_elements) == 3
    assert structure.body is not None
    assert {item.kind for item in structure.body.elements} >= {
        ElementKind.HEADING_1, ElementKind.HEADING_2, ElementKind.HEADING_3,
        ElementKind.HEADING_4, ElementKind.LIST, ElementKind.QUOTE,
        ElementKind.TABLE, ElementKind.FIGURE, ElementKind.CAPTION,
    }
    assert structure.attachment_note is not None
    assert structure.signature is not None
    assert [item.kind for item in structure.signature.elements] == [
        ElementKind.SIGNATURE_AGENCY, ElementKind.SIGNATURE_DATE, ElementKind.NOTE,
    ]
    assert [item.ordinal for item in structure.attachments] == [1, 2]
    assert all(item.starts_after_page_break for item in structure.attachments)
    assert all(item.span.elements[0].kind == ElementKind.PAGE_BREAK for item in structure.attachments)
    assert structure.boundary_rules == BOUNDARY_RULES
    assert all(span.confidence >= 0.85 for span in (
        structure.front_matter, structure.title.span, structure.attachment_note, structure.signature,
    ))
    assert all(span.evidence for span in (
        structure.front_matter, structure.title.span, structure.body.span,
        structure.attachment_note, structure.signature,
    ))


def test_full_tree_preserves_order_and_models_recipient_body_and_tail():
    page = [InlineToken("page_break")]
    data = DocumentData(paragraphs=[
        paragraph("全文结构标题", "title"),
        paragraph(
            "主送单位：",
            "addressing",
            meta={"recognized_type": "recipient"},
        ),
        paragraph("一、一级标题", "heading1"),
        paragraph("一级正文", "body"),
        paragraph("（一）二级标题", "heading2"),
        paragraph("二级正文", "body"),
        paragraph("1.三级标题", "heading3"),
        paragraph("三级正文", "body"),
        paragraph("（1）四级标题", "heading4"),
        paragraph("", "__table__"),
        paragraph("", "__image__"),
        paragraph("对象题注", "__object_caption__"),
        paragraph("附件：材料清单", "attachment_note"),
        paragraph("测试机关", "sign_org"),
        paragraph("2026年7月17日", "sign_date"),
        paragraph("来源说明", "note", meta={"recognized_type": "source_note"}),
        paragraph("附件1", "attachment_page_mark", tokens=page),
        paragraph("附件正文", "attachment_body"),
    ])

    structure = analyze_document_structure(data)

    assert structure.root is not None
    assert [child.kind for child in structure.root.children] == [
        StructureNodeKind.TITLE,
        StructureNodeKind.RECIPIENT,
        StructureNodeKind.BODY,
        StructureNodeKind.ATTACHMENT_NOTE,
        StructureNodeKind.SIGNATURE,
        StructureNodeKind.SOURCE_NOTE,
        StructureNodeKind.ATTACHMENT,
    ]
    body = structure.root.children[2]
    heading1 = body.children[0]
    heading2 = heading1.children[1]
    heading3 = heading2.children[1]
    heading4 = heading3.children[1]
    assert [heading1.heading_level, heading2.heading_level, heading3.heading_level, heading4.heading_level] == [1, 2, 3, 4]
    assert tree_indexes(structure.root) == list(range(len(structure.elements)))
    assert "全文结构标题" not in repr(structure.root)
    assert structure_statistics(structure) == {
        "structure_node_count": 16,
        "heading_count": 4,
        "attachment_count": 1,
        "structure_issue_count": 0,
        "structure_issue_codes": "",
    }


def test_tree_reports_heading_gaps_and_unknown_content_without_reordering():
    data = DocumentData(paragraphs=[
        paragraph("标题", "title"),
        paragraph("一、一级标题", "heading1"),
        paragraph("1.三级标题", "heading3"),
        paragraph("未知内容", "mystery"),
    ])

    structure = analyze_document_structure(data)

    assert structure.root is not None
    body = next(node for node in structure.root.children if node.kind == StructureNodeKind.BODY)
    heading1 = body.children[0]
    assert heading1.kind == StructureNodeKind.HEADING
    assert heading1.children[0].kind == StructureNodeKind.HEADING
    assert heading1.children[0].heading_level == 3
    assert heading1.children[0].children[0].kind == StructureNodeKind.UNKNOWN
    assert {issue.code for issue in structure.issues} == {
        "HEADING_LEVEL_JUMP",
        "STRUCTURE_UNKNOWN_CONTENT",
    }
    assert tree_indexes(structure.root) == list(range(len(structure.elements)))


def test_tree_keeps_unparented_heading_as_body_child_with_diagnostic():
    data = DocumentData(paragraphs=[
        paragraph("标题", "title"),
        paragraph("1.三级标题", "heading3"),
        paragraph("正文", "body"),
    ])

    structure = analyze_document_structure(data)

    body = next(node for node in structure.root.children if node.kind == StructureNodeKind.BODY)
    assert body.children[0].kind == StructureNodeKind.HEADING
    assert body.children[0].heading_level == 3
    assert any(issue.code == "HEADING_PARENT_MISSING" for issue in structure.issues)


def test_no_letterhead_and_title_date_is_not_signature():
    data = DocumentData(paragraphs=[
        paragraph("测试标题", "title"),
        paragraph("测试作者", "author_line"),
        paragraph("2026年7月17日", "date_line"),
        paragraph("正文", "body"),
    ])
    structure = analyze_document_structure(data)

    assert structure.front_matter is None
    assert structure.title is not None
    assert [item.kind for item in structure.title.metadata_elements] == [
        ElementKind.TITLE_METADATA, ElementKind.TITLE_METADATA,
    ]
    assert structure.signature is None


def test_meeting_title_metadata_belongs_to_document_title_structure():
    data = DocumentData(paragraphs=[
        paragraph("年度重点工作报告", "title"),
        paragraph("（2026年8月27日）", "meeting_title_meta"),
        paragraph("在全市重点工作会议上", "meeting_title_meta"),
        paragraph("正文", "body"),
    ])

    structure = analyze_document_structure(data)

    assert structure.title is not None
    assert [item.kind for item in structure.title.metadata_elements] == [
        ElementKind.TITLE_METADATA,
        ElementKind.TITLE_METADATA,
    ]


def test_body_date_does_not_form_signature_and_unknown_is_preserved():
    data = DocumentData(paragraphs=[
        paragraph("标题", "title"),
        paragraph("正文", "body"),
        paragraph("2026年7月17日", "body"),
        paragraph("无法识别", "mystery"),
    ])
    structure = analyze_document_structure(data)

    assert structure.signature is None
    assert structure.body is not None
    unknown = [item for item in structure.body.elements if item.kind == ElementKind.UNKNOWN]
    assert len(unknown) == 1
    assert unknown[0].confidence < 0.6


def test_attachment_note_and_content_are_separate():
    structure = analyze_document_structure(complete_data())

    note_indexes = {item.index for item in structure.attachment_note.elements}
    content_indexes = {item.index for block in structure.attachments for item in block.span.elements}
    assert note_indexes.isdisjoint(content_indexes)
    assert all(item.kind == ElementKind.ATTACHMENT_NOTE_ITEM for item in structure.attachment_note.elements)


def test_attachment_without_real_page_break_is_not_attachment_block():
    data = DocumentData(paragraphs=[
        paragraph("标题", "title"),
        paragraph("正文", "body"),
        paragraph("测试机关", "sign_org"),
        paragraph("2026年7月17日", "sign_date"),
        paragraph("附件1", "attachment_page_mark"),
        paragraph("附件正文", "attachment_body"),
    ])
    structure = analyze_document_structure(data)

    assert structure.attachments == ()
    assert any(
        item.kind == ElementKind.ATTACHMENT_TITLE
        for span in structure.unknown for item in span.elements
    )


def test_attachment_ordinal_preserves_arabic_and_chinese_numbering():
    page = [InlineToken("page_break")]
    data = DocumentData(paragraphs=[
        paragraph("标题", "title"), paragraph("正文", "body"),
        paragraph("附件2", "attachment_page_mark", tokens=page),
        paragraph("第二份附件", "attachment_body"),
        paragraph("附件十一", "attachment_page_mark", tokens=page),
        paragraph("第十一份附件", "attachment_body"),
    ])
    structure = analyze_document_structure(data)
    assert [item.ordinal for item in structure.attachments] == [2, 11]


def test_page_break_before_and_section_break_are_detected():
    data = DocumentData(paragraphs=[
        paragraph("标题", "title"),
        paragraph("正文", "body"),
        paragraph("附件1", "attachment_page_mark", meta={"page_break_before": True}),
        paragraph("附件正文", "attachment_body", meta={"sectPr": section_break()}),
    ])
    structure = analyze_document_structure(data)

    assert len(structure.attachments) == 1
    assert [item.evidence[0] for item in structure.elements if item.kind == ElementKind.PAGE_BREAK] == [
        "ooxml:pageBreakBefore", "ooxml:sectPr",
    ]


def test_continuous_section_break_is_not_a_page_break_or_attachment_boundary():
    data = DocumentData(paragraphs=[
        paragraph("标题", "title"),
        paragraph("正文", "body", meta={"sectPr": section_break("continuous")}),
        paragraph("附件1", "attachment_page_mark"),
        paragraph("附件正文", "attachment_body"),
    ])

    structure = analyze_document_structure(data)

    assert not [item for item in structure.elements if item.kind == ElementKind.PAGE_BREAK]
    assert structure.attachments == ()


@pytest.mark.parametrize("section_type", ("nextPage", "evenPage", "oddPage"))
def test_page_section_break_types_create_real_attachment_boundary(section_type: str):
    data = DocumentData(paragraphs=[
        paragraph("标题", "title"),
        paragraph("正文", "body", meta={"sectPr": section_break(section_type)}),
        paragraph("附件1", "attachment_page_mark"),
        paragraph("附件正文", "attachment_body"),
    ])

    structure = analyze_document_structure(data)

    assert [item.evidence for item in structure.elements if item.kind == ElementKind.PAGE_BREAK] == [
        ("ooxml:sectPr",)
    ]
    assert len(structure.attachments) == 1


def test_empty_spacing_does_not_change_structure():
    base = complete_data()
    with_unknown_blanks = deepcopy(base)
    # Importer normally removes empty paragraphs; retained unknowns must not act as boundaries.
    with_unknown_blanks.paragraphs.insert(8, paragraph("", "blank"))
    structure = analyze_document_structure(with_unknown_blanks)

    assert structure.title is not None
    assert structure.body is not None
    assert len(structure.attachments) == 2
    assert any(item.kind == ElementKind.UNKNOWN for item in structure.body.elements)


def test_signature_requires_agency_date_pair_and_keeps_note():
    data = DocumentData(paragraphs=[
        paragraph("标题", "title"), paragraph("正文", "body"),
        paragraph("测试机关", "sign_org"), paragraph("附注", "note"),
        paragraph("2026年7月17日", "sign_date"),
    ])
    structure = analyze_document_structure(data)
    assert structure.signature is not None
    assert structure.signature.start_index == 2
    assert structure.signature.end_index == 5


def test_analysis_is_deterministic_and_does_not_change_xml():
    data = complete_data()
    xml_nodes = [
        item.meta["paragraph_xml"]._p
        for item in data.paragraphs if "paragraph_xml" in item.meta
    ]
    before = [node.xml for node in xml_nodes]

    first = analyze_document_structure(data)
    second = analyze_document_structure(data)

    assert first == second
    assert before == [node.xml for node in xml_nodes]
    accounted = sorted(
        item.index
        for span in [
            first.front_matter, first.title.span, first.body.span,
            first.attachment_note, first.signature, *[block.span for block in first.attachments],
            *first.unknown,
        ] if span is not None
        for item in span.elements
    )
    assert accounted == list(range(len(first.elements)))
    assert len(accounted) == len(set(accounted))


def test_real_page_break_xml_is_detected_without_text_spacing():
    document = Document()
    value = document.add_paragraph("附件1")
    value.paragraph_format.page_break_before = True
    data = DocumentData(paragraphs=[
        paragraph("标题", "title"), paragraph("正文", "body"),
        paragraph("", "attachment_page_mark", meta={"paragraph_xml": value}),
        paragraph("附件正文", "attachment_body"),
    ])
    structure = analyze_document_structure(data)
    assert len(structure.attachments) == 1
    assert any(node.tag == qn("w:pageBreakBefore") for node in value._p.iter())


@pytest.mark.parametrize("label, expected", [
    ("附件2：问题整改记录表与示例图片。", [1, 2]),
    ("请参见附件2：问题整改记录表。", [1]),
    ("附件2：另一份不在目录的材料。", [1]),
])
@pytest.mark.parametrize("with_page_break", [True, False])
def test_declared_attachment_title_in_protected_picture_paragraph(label, expected, with_page_break):
    source = Document().add_paragraph(label)
    data = DocumentData(paragraphs=[
        paragraph("标题", "title"), paragraph("正文", "body"),
        paragraph("附件：1. 公共服务核查清单", "attachment_note"),
        paragraph("2. 问题整改记录表", "attachment_note_item"),
        paragraph("附件1", "attachment_page_mark", tokens=[InlineToken("page_break")] if with_page_break else []),
        paragraph("公共服务核查清单", "attachment_title"),
        paragraph("附件正文", "attachment_body"),
        paragraph("", "__image__", meta={"image_xml": source}),
        paragraph("", "__table__"),
    ])
    result = analyze_document_structure(data)
    assert [item.ordinal for item in result.attachments] == expected
    assert data.paragraphs[7].type_id == "__image__"
    assert source.text == label
    if len(expected) == 2:
        second = result.attachments[1]
        assert second.title_elements[0].text == label
        assert second.starts_after_page_break is False
        assert any(item.kind == ElementKind.TABLE for item in second.content_elements)
