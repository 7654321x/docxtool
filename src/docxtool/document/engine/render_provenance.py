"""Opt-in physical source tracing; it never changes the rendered DOCX."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
from pathlib import Path

from docx.oxml.ns import qn

from docxtool.document.analysis.document_structure import PROTECTED_ATTACHMENT_TITLE_EVIDENCE
from docxtool.document.source_tape import utf16_length

_CAPTURE = ContextVar("docxtool_capture_render_provenance", default=False)
TRACE_KEY = "render_provenance_v1"
SOURCE_PACKAGE_DIGEST = "render_provenance_source_sha256"
RENDERED_PACKAGE_DIGEST = "render_provenance_output_sha256"


def wps_navigation_bookmark(children):
    """Return the single collapsed bookmark WPS owns, not user bookmarks."""
    matches = []
    for offset, (start, end) in enumerate(zip(children, children[1:])):
        mark_id = start.get(qn("w:id"))
        if (start.tag == qn("w:bookmarkStart") and end.tag == qn("w:bookmarkEnd")
                and start.get(qn("w:name")) == "_GoBack" and mark_id and mark_id.isascii() and mark_id.isdecimal()
                and mark_id == end.get(qn("w:id")) and not len(start) and not len(end)
                and not any((v or "").strip() for v in (start.text, end.text, start.tail, end.tail))
                and set(start.attrib) == {qn("w:id"), qn("w:name")}
                and set(end.attrib) == {qn("w:id")}):
            matches.append(offset)
    return matches[0] if len(matches) == 1 else None


def writable_breaks(paragraph):
    """Identify plain text separated only by unambiguous manual controls.

    Keep physical UTF-16 positions and the actual XML spelling for readback.
    Section ends, fields, list definitions and object boundaries stay opaque.
    """
    if not paragraph._p.xpath("./w:r/w:br | ./w:r/w:cr"):
        return ()
    if (paragraph._p.xpath("./w:pPr/w:sectPr")
            or any(c.tag not in (qn("w:pPr"), qn("w:r")) for c in paragraph._p)):
        return ()
    positions, offset, visible = [], 0, False
    for run in paragraph.runs:
        for node in run._r:
            if node.tag == qn("w:rPr"):
                continue
            if node.tag == qn("w:t"):
                text = node.text or ""
                if any(ch in text for ch in "\t\r\n\f\v") or len(node):
                    return ()
                visible |= bool(text.strip())
                offset += utf16_length(text)
                continue
            if len(node) or node.text:
                return ()
            if node.tag == qn("w:lastRenderedPageBreak") and not node.attrib:
                continue
            if node.tag == qn("w:cr") and not node.attrib:
                kind = "cr"
            elif node.tag == qn("w:br") and dict(node.attrib) in (
                {}, {qn("w:type"): "textWrapping"}, {qn("w:type"): "page"},
            ):
                kind = node.get(qn("w:type"), "br")
            else:
                return ()
            positions.append((offset, kind))
            offset += 1
    return tuple(positions) if visible else ()


def requires_native_anchor(paragraph):
    """Preserve opaque controls and user bookmarks in the WPS reference."""
    if paragraph._p.xpath("./w:r/w:br | ./w:r/w:cr"):
        return not writable_breaks(paragraph)
    children = list(paragraph._p)
    marks = [i for i, node in enumerate(children)
             if node.tag in (qn("w:bookmarkStart"), qn("w:bookmarkEnd"))]
    if not marks:
        return False
    # A single movable, collapsed navigation marker is still writable.
    return len(marks) != 2 or wps_navigation_bookmark(children) is None


def package_digest(path):
    digest = sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


@contextmanager
def capture_render_provenance(enabled=True):
    """Make the next synchronous export on this context include a source trace."""
    token = _CAPTURE.set(enabled)
    try:
        yield
    finally:
        _CAPTURE.reset(token)


class RenderProvenance:
    def __init__(self, doc_data):
        self.by_output = {}
        self.source_digest = package_digest(doc_data.filepath)
        self.protected_attachment_starts = {
            id(doc_data.paragraphs[title.source_index])
            for attachment in getattr(getattr(doc_data, "recognition_structure", None), "attachments", ())
            if not attachment.starts_after_page_break
            for title in attachment.title_elements
            if title.source_index is not None and PROTECTED_ATTACHMENT_TITLE_EVIDENCE in title.evidence
        }
        self.by_source = {
            paragraph._p: features
            for kind, _, paragraph, *features_row in doc_data.source_body_blocks
            if kind == "paragraph" and features_row
            for features in features_row[:1]
        }

    def record(self, output_element, item, source=None, *, attachment_text_before=None):
        features = item.features
        if features is None and source is not None:
            features = self.by_source.get(getattr(source, "_element", source))
        if features is None:
            return
        raw = features.source_physical_text
        index = features.source_physical_paragraph_index
        if not isinstance(raw, str) or type(index) is not int or index < 0:
            return
        if item.meta.get("render_source_physical_paragraph_indexes"):
            # A coalesced paragraph has no single source owner.
            return
        self.by_output[output_element] = {
            "source_index": index, "source_length_utf16": utf16_length(raw),
            "source_sha256": sha256(raw.encode("utf-8")).hexdigest(),
            "start_utf16": features.source_start_utf16,
            "end_utf16": features.source_end_utf16,
            "preserved": item.type_id.startswith("__"),
        }
        if item.type_id == "title2":
            # Only the resolved Engine role, not the built-in style ID/name,
            # authorizes the host's narrow neighboring-blank behavior.
            self.by_output[output_element]["body_short_title"] = True
        if attachment_text_before is not None:
            self.by_output[output_element]["attachment_text_before"] = attachment_text_before
        if item.type_id == "addressing" and "front-recipient" in (item.meta.get("recognition_evidence") or ()):
            self.by_output[output_element]["front_recipient"] = True
        if id(item) in self.protected_attachment_starts:
            self.by_output[output_element]["protected_attachment_page_break"] = True

    def finish(self, document):
        # Some finalizers insert, split or move paragraphs. Resolve persistent XML
        # object identity only *after* finalization; never guess from equal text.
        return [
            dict(self.by_output.get(p._p, {}), output_index=index)
            for index, p in enumerate(document.paragraphs)
        ]


def make_render_provenance(doc_data):
    return RenderProvenance(doc_data) if _CAPTURE.get() else None
