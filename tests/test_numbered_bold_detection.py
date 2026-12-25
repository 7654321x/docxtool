import logging
import tempfile
import unittest
from pathlib import Path

from docx import Document

from docxtool.document.importer import DocxImporter
from docxtool.document.recognition.numbering import find_numbered_bold_pos
from docxtool.document.style_config import StyleRule, logger


def _rules():
    return [StyleRule.default_for_row(i) for i in range(10)]


class NumberedBoldDetectionTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(logger.setLevel, logger.level)
        logger.setLevel(logging.ERROR)

    def test_yishi_body_uses_numbered_bold(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "source.docx"
            doc = Document()
            doc.add_paragraph("一、一级标题")
            doc.add_paragraph(
                "一是加强理论武装，把牢正确履职方向。"
                "坚持把学习贯彻习近平总书记关于树立和践行正确政绩观的重要论述作为重要政治任务。"
            )
            doc.save(src)

            data = DocxImporter().load(str(src), _rules())
            body = next(p for p in data.paragraphs if p.text.startswith("一是加强理论武装"))

            self.assertTrue(body.meta.get("numbered_bold"))
            self.assertNotIn("inline_lead_bold", body.meta)

    def test_special_bold_does_not_match_inside_ordinary_words(self):
        examples = (
            "紧盯执法办案第一要务，不断加强新时代审判工作。",
            "发展是第一要务，维护公平正义。",
            "严格落实第一要求，不断提升工作质量。",
            "落实统一要求和具体任务。",
            "第一要务是维护公平正义。",
            "正文 一是完善机制。",
        )
        for text in examples:
            with self.subTest(text=text):
                self.assertEqual(find_numbered_bold_pos(text), -1)

    def test_special_bold_only_after_punctuation_or_at_paragraph_start(self):
        examples = (
            "一是提高效率。继续抓好工作。",
            "  一要依法办案。后续正文。",
            "说明完毕。二要完善机制。后续内容。",
            "有关要求； 三是落实责任。继续推进。",
            "依据规定， 一要强化监督。其他正文。",
            "开篇“ 一是认真落实。后续内容。",
        )
        for text in examples:
            with self.subTest(text=text):
                offset = find_numbered_bold_pos(text)
                self.assertGreaterEqual(offset, 0)
                self.assertIn(text[offset:offset + 2], ("一是", "一要", "二要", "三是"))

    def test_screenshot_body_word_does_not_set_numbered_bold_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "source.docx"
            text = (
                "下一五年，区法院将坚持以习近平新时代中国特色社会主义思想为指导，"
                "深入践行习近平法治思想，紧盯执法办案第一要务，不断加强新时代"
                "审判工作，切实维护公平正义。"
            )
            doc = Document()
            doc.add_paragraph("一、下一步工作安排")
            doc.add_paragraph(text)
            doc.save(src)

            data = DocxImporter().load(str(src), _rules())
            body = next(p for p in data.paragraphs if "第一要务" in p.text)
            self.assertEqual(body.type_id, "body")
            self.assertFalse(body.meta.get("numbered_bold"))

    def test_date_after_role_name_is_detected_as_date_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "source.docx"
            doc = Document()
            doc.add_paragraph("在理论学习中心组学习会上的发言")
            doc.add_paragraph("杨明远")
            doc.add_paragraph("（2026年7月  日）")
            doc.add_paragraph("各位同志：")
            doc.save(src)

            data = DocxImporter().load(str(src), _rules())
            types_by_text = {p.text: p.type_id for p in data.paragraphs}

            self.assertEqual(types_by_text["杨明远"], "role_name")
            self.assertEqual(types_by_text["（2026年7月  日）"], "date_line")


if __name__ == "__main__":
    unittest.main()
