"""Official, Paper and SDK application calls share one stage-coordination owner."""

from __future__ import annotations

from docx import Document

from apps.paper.service import PaperService
from docxtool.application.document_pipeline import DocumentPipeline
from docxtool.application.official_document import format_official_document
from docxtool.sdk.recognition import recognize_docx


def test_official_and_paper_use_same_pipeline_stage_owner(tmp_path, monkeypatch):
    source = tmp_path / "source.docx"
    official_target = tmp_path / "official.docx"
    paper_target = tmp_path / "paper.docx"
    doc = Document()
    doc.add_paragraph("第一章 绪论")
    doc.add_paragraph("这是一段正文。")
    doc.save(source)

    events = []
    original = DocumentPipeline.run_stage

    def recorded(self, stage, callback):
        events.append((self.document_type, self.operation, stage))
        return original(self, stage, callback)

    monkeypatch.setattr(DocumentPipeline, "run_stage", recorded)

    official = format_official_document(source, official_target)
    assert official_target.is_file()
    assert official.output_path == str(official_target)

    paper = PaperService().format(source, paper_target, "science_general")
    assert paper_target.is_file()
    assert paper["paragraph_count"] > 0

    recognize_docx(source)
    assert ("official", "recognize", "config") in events
    assert ("official", "recognize", "recognize") in events
    assert ("official", "format", "render") in events
    assert ("official", "format", "verify") in events
    assert [stage for domain, action, stage in events
            if domain == "paper" and action == "format"] == [
        "import", "recognize", "normalize", "plan", "render", "verify"
    ]
    assert events.count(("official", "recognize", "recognize")) == 2
