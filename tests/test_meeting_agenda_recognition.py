"""Meeting agenda material labels, independent titles and recipients.

Regression for the printed meeting material whose first line used to absorb
the real title and whose '馆务会：' recipient used to fall back to body.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt

from docxtool.application.official_document import (
    format_recognized_official_document,
    recognize_official_document,
)
from docxtool.document.text.front_matter import (
    is_meeting_agenda_material_marker,
    is_recipient_colon_line,
)


BODY = (
    "为进一步加强馆机关内部管理，严明工作纪律，改进工作作风，提高工作效率，"
    "规范干部职工日常考勤、请假审批、外出报备及考核结果运用等工作，"
    "结合本馆实际，在2021年3月制定的《机关考勤及请销假制度》基础上进行修订。"
    "主要对日常考勤管理、请假类别与基本程序、审批权限、备案与销假、"
    "结果运用等进一步作出明确规定及调整。"
)


@pytest.mark.parametrize(
    "text",
    (
        "〔2026〕第17次馆务会会议题 材料",
        "2026年第17次馆务会会议题材料",
        "（2026年）第17次馆务会会议题材料",
        "（2025）第3次院务会审议议题材料",
        "第八次党委会会议材料",
        "〔2026〕第8次党组会议题材料",
        "〔2026〕第17次馆长办公会会议议题材料",
    ),
)
def test_meeting_agenda_material_is_explicit_front_marker(text: str) -> None:
    assert is_meeting_agenda_material_marker(text)


@pytest.mark.parametrize(
    "text",
    (
        "关于提请审议修订考勤及请销假制度的意见",
        "〔2026〕第17次馆务会会议纪要",
        "关于第17次馆务会会议题材料的通知",
        "第17次馆务会会议安排",
        "为进一步做好第17次馆务会会议材料准备工作。",
        "关于加强机关内部管理的报告",
        "2026年第17次会议召开情况的报告",
        "关于进一步做好会议题材料起草工作的意见",
    ),
)
def test_normal_titles_and_body_are_not_agenda_material_markers(text: str) -> None:
    assert not is_meeting_agenda_material_marker(text)


@pytest.mark.parametrize(
    "text",
    (
        "馆务会：",
        "院务会:",
        "党组会：",
        "学校党委会：",
        "董事会：",
        "集团董事会：",
    ),
)
def test_meeting_body_recipients_are_recognized_by_shared_colon_fact(text: str) -> None:
    assert is_recipient_colon_line(text)


@pytest.mark.parametrize(
    "text",
    (
        "工作要求：",
        "主要内容：",
        "会议时间：",
        "注意事项：",
        "本次会议：",
        "会议纪要：",
        "工作情况：请认真落实。",
    ),
)
def test_narrative_or_key_value_colon_lines_are_not_meeting_recipients(text: str) -> None:
    assert not is_recipient_colon_line(text)


@pytest.mark.parametrize(
    ("marker", "title", "recipient"),
    (
        (
            "〔2026〕第17次馆务会会议题 材料",
            "关于提请审议修订考勤及请销假制度的意见",
            "馆务会：",
        ),
        (
            "（2025）第3次院务会审议议题材料",
            "关于调整人员考核办法的请示",
            "院务会：",
        ),
        (
            "第八次党委会会议材料",
            "关于进一步加强值班值守工作的报告",
            "学校党委会：",
        ),
        (
            "2026年第17次院务会会议题材料",
            "关于进一步加强机关内部管理的意见",
            "党组会：",
        ),
    ),
)
def test_meeting_material_title_recipient_and_body_are_separate_in_real_docx(
    tmp_path: Path, marker: str, title: str, recipient: str
) -> None:
    source = tmp_path / "meeting_source.docx"
    destination = tmp_path / "meeting_formatted.docx"
    expected = [marker, title, recipient, BODY]
    doc = Document()
    for index, text in enumerate(expected):
        paragraph = doc.add_paragraph(text)
        if index in (0, 1):
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        elif index == 3:
            paragraph.paragraph_format.first_line_indent = Pt(24)
    doc.save(source)

    recognition = recognize_official_document(
        source,
        processing_strategy="structural",
        recognition_mode="authoritative",
        strict_preservation=True,
    )
    paragraphs = [paragraph for paragraph in recognition.document.paragraphs if paragraph.text.strip()]
    assert [p.text for p in paragraphs] == expected
    assert [p.type_id for p in paragraphs] == [
        "meeting_title_meta",
        "title",
        "addressing",
        "body",
    ]

    formatted = format_recognized_official_document(
        recognition, destination, page_number_enabled=False,
    )
    assert Path(formatted.output_path).is_file()
    rendered = Document(destination)
    assert [p.text for p in rendered.paragraphs if p.text.strip()] == expected
    body_paragraph = next(p for p in rendered.paragraphs if p.text == BODY)
    assert not any(run.bold for run in body_paragraph.runs if run.text)


def test_regular_title_and_plain_colon_body_do_not_become_meeting_metadata(
    tmp_path: Path,
) -> None:
    source = tmp_path / "ordinary_report.docx"
    doc = Document()
    doc.add_paragraph("关于加强干部教育管理工作的报告")
    doc.add_paragraph("主要内容：")
    doc.add_paragraph("请各部门结合实际认真落实相关工作要求。")
    doc.save(source)
    recognized = recognize_official_document(
        source, processing_strategy="structural",
        recognition_mode="authoritative", strict_preservation=True,
    )
    found = [p.type_id for p in recognized.document.paragraphs if p.text.strip()]
    assert found[0] == "title"
    assert "meeting_title_meta" not in found
    assert found[1] not in {"addressing", "meeting_title_meta"}

def test_meeting_recipient_label_after_body_is_not_front_recipient(
    tmp_path: Path,
) -> None:
    source = tmp_path / "body_meeting_label.docx"
    doc = Document()
    doc.add_paragraph("关于进一步规范工作流程的报告")
    doc.add_paragraph(
        "现将工作情况说明如下。根据有关规定，提出以下事项，供内部研究。"
    )
    doc.add_paragraph("馆务会：")
    doc.add_paragraph("这里是正文中引用的一项会议相关事项。")
    doc.save(source)
    recognized = recognize_official_document(
        source, processing_strategy="structural",
        recognition_mode="authoritative", strict_preservation=True,
    )
    paragraphs = [p for p in recognized.document.paragraphs if p.text.strip()]
    assert paragraphs[2].type_id == "body"


def test_short_complete_title_after_material_marker_is_independent(
    tmp_path: Path,
) -> None:
    source = tmp_path / "short_title.docx"
    doc = Document()
    for text in (
        "〔2026〕第17次馆务会会议题材料",
        "改革方案",
        "馆务会：",
        "为进一步完善相关制度，提出以下意见。",
    ):
        doc.add_paragraph(text)
    doc.save(source)
    recognized = recognize_official_document(
        source, processing_strategy="structural",
        recognition_mode="authoritative", strict_preservation=True,
    )
    assert [p.type_id for p in recognized.document.paragraphs if p.text.strip()] == [
        "meeting_title_meta", "title", "addressing", "body",
    ]
