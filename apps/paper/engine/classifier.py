from __future__ import annotations

import re

from ..core.models import DocumentData, FormatConfig
from ..infra.logging_utils import bind_log_context, log_event, preview_text


REFERENCE_STOP_TYPES = {"acknowledgments", "afterword", "appendix", "heading1", "conclusion"}
REFERENCE_ENTRY_TYPES = {"body", "heading4", "references_entry"}
FRONT_START_TYPES = {"chinese_abstract", "english_abstract", "toc"}
FRONT_START_RE = re.compile(r"^(摘\s*要|Abstract|目\s*录|目录)$", re.IGNORECASE)
def _neighbor_preview(doc: DocumentData, index: int) -> dict[str, str]:
    context: dict[str, str] = {}
    if index > 0:
        context["prev"] = preview_text(doc.paragraphs[index - 1].text)
    if index + 1 < len(doc.paragraphs):
        context["next"] = preview_text(doc.paragraphs[index + 1].text)
    return context


def _propagate_references_safely(doc: DocumentData) -> None:
    refs_active = False
    for index, paragraph in enumerate(doc.paragraphs):
        if paragraph.type_id == "references":
            refs_active = True
            log_event(
                "classify.references.start",
                paragraph_id=paragraph.id,
                text_preview=paragraph.text,
                paragraph_type=paragraph.type_id,
                rule_id="CLASSIFY_REFERENCE_SECTION_001",
                reason="references heading enables reference-entry propagation",
                result="OK",
                context=_neighbor_preview(doc, index),
            )
            continue
        if refs_active and paragraph.type_id in REFERENCE_STOP_TYPES:
            refs_active = False
            log_event(
                "classify.references.stop",
                paragraph_id=paragraph.id,
                text_preview=paragraph.text,
                paragraph_type=paragraph.type_id,
                rule_id="CLASSIFY_REFERENCE_SECTION_STOP_001",
                reason=f"stop propagation because paragraph type is {paragraph.type_id}",
                result="OK",
                context=_neighbor_preview(doc, index),
            )
            continue
        if refs_active and paragraph.type_id in REFERENCE_ENTRY_TYPES:
            previous_type = paragraph.type_id
            paragraph.type_id = "references_entry"
            log_event(
                "classify.references.entry",
                paragraph_id=paragraph.id,
                text_preview=paragraph.text,
                paragraph_type=paragraph.type_id,
                rule_id="CLASSIFY_REFERENCE_ENTRY_001",
                reason="paragraph inside active references block becomes references_entry",
                before={"type": previous_type},
                after={"type": paragraph.type_id},
                result="OK",
                context=_neighbor_preview(doc, index),
            )


def _is_front_start(paragraph) -> bool:
    text = paragraph.text.strip()
    raw_text = str(paragraph.meta.get("raw_text") or "").strip()
    return (
        paragraph.type_id in FRONT_START_TYPES
        or bool(FRONT_START_RE.match(text))
        or bool(raw_text and FRONT_START_RE.match(raw_text))
    )


def _mark_pre_front_content_passthrough(doc: DocumentData) -> None:
    front_index = next(
        (index for index, paragraph in enumerate(doc.paragraphs) if _is_front_start(paragraph)),
        None,
    )
    if front_index is None or front_index == 0:
        return

    pre_front = doc.paragraphs[:front_index]
    if not all(paragraph.type_id in {"cover", "title"} for paragraph in pre_front):
        return

    for index, paragraph in enumerate(pre_front):
        log_event(
            "classify.passthrough",
            paragraph_id=paragraph.id,
            text_preview=paragraph.text,
            paragraph_type=paragraph.type_id,
            rule_id="CLASSIFY_PREFRONT_PASSTHROUGH_001",
            reason="pre-front content keeps its semantic type while rendering reuses original Word XML",
            before={
                "type": paragraph.type_id,
                "renderPassthrough": bool(paragraph.meta.get("render_passthrough")),
            },
            after={"type": paragraph.type_id, "renderPassthrough": True},
            result="OK",
            context=_neighbor_preview(doc, index),
        )
        paragraph.meta["render_passthrough"] = True


def classify_document(doc: DocumentData, config: FormatConfig) -> DocumentData:
    with bind_log_context(stage="classify", engine="ClassifyEngine", module="ParagraphClassifier"):
        log_event("classify_document.start", paragraph_count=len(doc.paragraphs), result="OK")
        _mark_pre_front_content_passthrough(doc)
        _propagate_references_safely(doc)
        log_event("classify_document.done", paragraph_count=len(doc.paragraphs), result="OK")
        return doc
