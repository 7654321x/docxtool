from docxtool.document.engine.render_text import (
    attachment_item_wrap_start_chars,
    attachment_note_wrap_start_chars,
    strip_heading_numbering,
)


def test_attachment_note_wrap_start_chars_handles_numbered_and_plain_notes() -> None:
    assert attachment_note_wrap_start_chars("附件：材料") == 5
    assert attachment_note_wrap_start_chars("附件：1. 材料") == 8
    assert attachment_note_wrap_start_chars("附件：12、材料") == 9


def test_attachment_item_wrap_start_chars_aligns_after_item_number() -> None:
    assert attachment_item_wrap_start_chars("材料") == 8
    assert attachment_item_wrap_start_chars("1. 材料") == 8
    assert attachment_item_wrap_start_chars("12、材料") == 9


def test_strip_heading_numbering_removes_only_leading_heading_tokens() -> None:
    assert strip_heading_numbering("一、标题") == "标题"
    assert strip_heading_numbering("（一）标题") == "标题"
    assert strip_heading_numbering("3..标题") == "标题"
    assert strip_heading_numbering("正文中的一、不是段首") == "正文中的一、不是段首"

def test_strip_heading_numbering_preserves_decimal_prose() -> None:
    assert strip_heading_numbering("15.6米宽幅管廊同步建设。") == "15.6米宽幅管廊同步建设。"
    assert strip_heading_numbering("3.5万元资金已经落实。") == "3.5万元资金已经落实。"
    assert strip_heading_numbering("12.5%指标已经完成。") == "12.5%指标已经完成。"


def test_numbered_note_indent_measures_only_literal_fixed_width_prefixes() -> None:
    from docxtool.document.engine.render_text import attachment_number_indent

    assert attachment_number_indent("附件: 1. 名称", first_item=True, left=2) == (5, 2, 6.5)
    assert attachment_number_indent("　１０、名称", first_item=False, left=5) == (5, 4, 8)
    assert attachment_number_indent("附件：普通材料", first_item=True, left=2) is None
    assert attachment_number_indent("\t2. 表格", first_item=False, left=5) is None
    assert attachment_number_indent("2.\t表格", first_item=False, left=5) is None
    assert attachment_number_indent("附件2：问题整改", first_item=True, left=2) is None
