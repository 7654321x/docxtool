from types import SimpleNamespace

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH

from docxtool.document.importer import DocxImporter
from docxtool.document.models import ParagraphData
from docxtool.document.recognition import RecognitionConfig, apply_recognition
from docxtool.document.source_tape import canonicalize_text, utf16_length
from docxtool.document.style_config import StyleRule
from docxtool.document.text.source_locator import build_physical_source_features


def _paragraph(text, type_id="body", index=0, **meta):
    numbering_prefix = meta.pop("numbering_prefix", "")
    segment_numbering_features = meta.pop("segment_numbering_features", numbering_prefix)
    bold_char_ratio = meta.pop("bold_char_ratio", 0.0)
    return SimpleNamespace(
        text=text,
        original_text=text,
        type_id=type_id,
        features=SimpleNamespace(
            paragraph_index=index,
            alignment=meta.pop("alignment", ""),
            style_name=meta.pop("style_name", ""),
            bold=bold_char_ratio >= 0.65,
            bold_char_ratio=bold_char_ratio,
            font_size_pt=None,
            numbering_prefix=numbering_prefix,
            segment_numbering_features=segment_numbering_features,
        ),
        meta=meta,
    )


def _document(*paragraphs, mode="NORMAL"):
    return SimpleNamespace(paragraphs=list(paragraphs), doc_mode=mode)


def _rules():
    return [StyleRule.default_for_row(index) for index in range(10)]


def _recognize_lines(lines, tmp_path, *, via_docx, recognition_mode="authoritative"):
    """Exercise the decoder or real structural import with the same source lines."""
    if via_docx:
        document = Document()
        for index, text in enumerate(lines):
            paragraph = document.add_paragraph(text)
            if index == 0:
                paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        source = tmp_path / "recognition.docx"
        document.save(source)
        return DocxImporter().load(
            str(source),
            _rules(),
            features={"processing": {"strategy": "structural"}},
            recognition_mode=recognition_mode,
        )

    paragraphs = []
    for index, text in enumerate(lines):
        features = build_physical_source_features(text, index)
        features.alignment = "CENTER" if index == 0 else ""
        paragraphs.append(ParagraphData(
            text=text,
            original_text=text,
            type_id="title" if index == 0 else "body",
            features=features,
        ))
    data = _document(*paragraphs)
    apply_recognition(data, RecognitionConfig(mode=recognition_mode))
    return data


def _assert_lines_and_locators(data, lines, *, expected_texts=None):
    """Assert whole-paragraph source conservation for unsplit recognition cases."""
    assert len(data.paragraphs) == len(lines)
    assert [paragraph.text for paragraph in data.paragraphs] == (
        lines if expected_texts is None else expected_texts
    )
    for index, (paragraph, text) in enumerate(zip(data.paragraphs, lines)):
        assert paragraph.original_text == text
        features = paragraph.features
        assert features.source_physical_paragraph_index == index
        assert features.source_physical_text == features.source_fragment_text == text
        assert features.source_start_utf16 == 0
        assert features.source_end_utf16 == utf16_length(text)
        assert features.source_canonical_fragment_text == canonicalize_text(text)
        assert features.source_canonical_start_utf16 == 0
        assert features.source_canonical_end_utf16 == utf16_length(canonicalize_text(text))
        assert features.source_locator_status == "confirmed"
        assert features.source_locator_warnings == ()
        assert (features.segment_index, features.segment_count) == (0, 1)
