"""Build a single-agency bookmark from a live WPS snapshot, never from a disk document."""

from __future__ import annotations

from dataclasses import replace
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph

from docxtool.document.analysis.letterhead import detect_letterhead
from docxtool.document.configuration.validation import load_rules_and_settings
from docxtool.document.letterhead_config import SEPARATOR_COLOR
from docxtool.security import validate_docx_integrity
from docxtool.document.configuration.wps_profile import execution_profile

from .add_letterhead import (
    LetterheadCommandError,
    _page_settings,
    inspect_document_letterhead,
    normalize_letterhead_request,
    render_letterhead,
)
from .flat_opc import flat_opc_to_docx
from .logging_adapter import log_event
from .native_transport import NativeSnapshot, _SHA256
from .transport.protocol import error_code

LETTERHEAD_ROUTES = frozenset(
    "/v1/letterhead/native/" + action
    for action in ("snapshot-start", "snapshot-chunk", "inspect", "prepare", "release")
)
_AMBIGUOUS = "WPS_LETTERHEAD_EXISTING_AMBIGUOUS"
_CHANGED = "WPS_LETTERHEAD_DOCUMENT_CHANGED"
# Do not remove hidden content, section boundaries, comments, fields, pictures,
# tracked edits or a user's bookmark just because the text resembles a number.
_PREFIX_ELEMENTS = {qn("w:" + name) for name in ("p", "pPr", "r", "rPr", "t", "tab", "proofErr")}
_STAR_GROUP = "{urn:schemas-microsoft-com:vml}group"


_REVISION_TAGS = {qn("w:" + tag) for tag in (
    "ins", "del", "moveFrom", "moveTo", "pPrChange", "rPrChange", "sectPr", "delText",
)}
_HIDDEN_TAGS = {qn("w:" + tag) for tag in ("vanish", "webHidden", "specVanish")}


def _check_visible(element):
    for node in element.iter():
        if (node.tag in _REVISION_TAGS
                or node.tag in _HIDDEN_TAGS and node.get(qn("w:val"), "1") not in {"0", "false", "off"}):
            raise LetterheadCommandError(_AMBIGUOUS)


def _prefix(document, detection):
    if detection.status == "none":
        return []
    indexes = detection.protected_body_indexes
    children = list(document._element.body)
    if not indexes or indexes != tuple(range(len(indexes))) or len(children) <= len(indexes):
        raise LetterheadCommandError(_AMBIGUOUS)
    result = []
    checked_styles = set()
    for index in indexes:
        node = children[index]
        if node.tag != qn("w:p"):
            raise LetterheadCommandError(_AMBIGUOUS)
        _check_visible(node)
        paragraph = Paragraph(node, document._body)
        for style in [paragraph.style] + [run.style for run in paragraph.runs]:
            while style and style.style_id not in checked_styles:
                checked_styles.add(style.style_id)
                _check_visible(style.element)
                style = style.base_style
        star = False
        for child in node.iterchildren():
            if child.tag not in _PREFIX_ELEMENTS:
                raise LetterheadCommandError(_AMBIGUOUS)
            if child.tag != qn("w:r"):
                continue
            for item in child.iterchildren():
                if item.tag in _PREFIX_ELEMENTS:
                    continue
                if (not star and item.tag == qn("w:pict") and len(item) == 1
                        and item[0].tag == _STAR_GROUP and item[0].get("id") == "DocxToolLetterheadStarSeparator"
                        and not item.xpath(".//*[local-name()='imagedata' or local-name()='textbox']")):
                    star = True
                    continue
                raise LetterheadCommandError(_AMBIGUOUS)
        result.append({"text": paragraph.text, "star": star})
    # Never swallow the first ordinary blank paragraph after a separator.
    while result and not result[-1]["text"] and not result[-1]["star"]:
        last = children[len(result) - 1]
        if last.find(".//" + qn("w:pBdr")) is not None:
            break
        result.pop()
    if not result:
        raise LetterheadCommandError(_AMBIGUOUS)
    return result


def _font_runs(elements, document):
    """Return the actual post-split font ranges, never text search offsets."""
    for index, element in enumerate(elements):
        position = 0
        for run in Paragraph(element, document._body).runs:
            start = position
            position += len(run.text.encode("utf-16-le")) // 2
            if not run.text or run.text == "\t":
                continue
            fonts = run._r.rPr.rFonts
            western = fonts.get(qn("w:hint")) == "default"
            yield {
                "index": index, "start": start, "end": position,
                "western": western, "font": fonts.get(qn("w:ascii" if western else "w:eastAsia")),
                "size_pt": run.font.size.pt,
            }


def _fragment(target, settings, payload, *, rules=None, mark_format=None):
    # The source package is *never* copied into the fragment. The trailing
    # out-of-bookmark paragraph makes the separator's paragraph mark part of
    # the insertion, without importing a section break or the destination title.
    document = Document()
    anchor = document.add_paragraph()
    output = render_letterhead(document, payload, detect_letterhead(document), settings,
                               rules=rules, mark_format=mark_format)
    elements = output.protected_elements
    bookmark = "WpsHead" + uuid4().hex
    start = OxmlElement("w:bookmarkStart")
    start.set(qn("w:id"), "1")
    start.set(qn("w:name"), bookmark)
    elements[0].append(start)
    end = OxmlElement("w:bookmarkEnd")
    end.set(qn("w:id"), "1")
    anchor._p.append(end)
    section = document._element.body.sectPr
    if section is not None:
        document._element.body.remove(section)
    document.save(target)
    validate_docx_integrity(target)
    paragraphs = [
        {"text": Paragraph(element, document._body).text,
         "star": element.find(".//" + _STAR_GROUP) is not None}
        for element in elements
    ]
    mark_index = next(i for i, p in enumerate(paragraphs) if p["text"])
    mark = Paragraph(elements[mark_index], document._body)
    # WPS Color is a COLORREF (BGR); the OOXML source uses RGB.
    color = int.from_bytes(bytes(mark.runs[0].font.color.rgb), "little")
    return {
        "fragment_path": str(target),
        "bookmark": bookmark,
        "paragraphs": paragraphs,
        "mark_index": mark_index,
        "mark_size_pt": mark.style.font.size.pt,
        "mark_color": color,
        "separator_color": int.from_bytes(bytes.fromhex((mark_format or {}).get("separator_color", SEPARATOR_COLOR)), "little"),
        "font_runs": list(_font_runs(elements, document)),
        "separator_style": payload["separator_style"],
    }


class NativeLetterhead:
    """One host-owned, single-use inspection; the modal dialog holds no full document."""

    def __init__(self):
        self.snapshot = None
        self.fragment = None
        self.inspection = None
        self.request_id = ""
        self.generation = 0

    def close(self, request_id=None):
        if request_id is not None and self.request_id != request_id:
            return
        if self.snapshot is not None:
            self.snapshot.close()
            self.snapshot = None
        self.inspection = None
        if self.fragment is not None:
            self.fragment.cleanup()
            self.fragment = None
        self.request_id = ""
        self.generation = 0

    def dispatch(self, bridge, path, body, request_id):
        action = path.rsplit("/", 1)[-1]
        generation = body.get("host_generation")
        context = body.get("host_context_id")
        bridge.validate_host(context, generation)
        if not request_id:
            raise LetterheadCommandError("WPS_REQUEST_ID_MISSING")
        if action == "release":
            self.close(request_id)
            return {"released": True}
        started = monotonic()
        try:
            if action == "snapshot-start":
                identity, revision = body.get("document_identity"), body.get("document_revision")
                if not all(isinstance(v, str) and _SHA256.fullmatch(v) for v in (identity, revision)):
                    raise LetterheadCommandError("WPS_NATIVE_DOCUMENT_IDENTITY_INVALID")
                bridge.letterhead_command(context, generation, request_id, identity, inspect=True)
                if self.request_id == request_id:
                    raise LetterheadCommandError("WPS_NATIVE_SNAPSHOT_ALREADY_STARTED")
                self.close()
                self.request_id, self.generation = request_id, generation
                self.snapshot = NativeSnapshot(request_id, "", generation, identity, revision, "")
                return {"snapshot_id": self.snapshot.token}
            if self.generation != generation:
                raise LetterheadCommandError(_CHANGED)
            if action == "prepare":
                result, profile_info = self._prepare(bridge, context, request_id, body)
            else:
                snapshot = self.snapshot
                if (snapshot is None or request_id != self.request_id
                        or body.get("snapshot_id") != snapshot.token):
                    raise LetterheadCommandError("WPS_NATIVE_SNAPSHOT_NOT_FOUND")
                if action == "snapshot-chunk":
                    snapshot.append(body.get("index"), body.get("text"))
                    return {"received_chunks": snapshot.chunk_count}
                try:
                    result = self._inspect(snapshot, body.get("chunk_count"))
                finally:
                    snapshot.close()
                    self.snapshot = None
                profile_info = {"replaceable": result["replaceable"], "previous_status": result["status"]}
            message = "版头片段已生成，尚未写入文档" if action == "prepare" else "当前文档版头检测完成"
            log_event("INFO", "letterhead", f"letterhead.native.{action}.completed", message, {
                "request_id": request_id, "stage": action, "host_generation": generation,
                "duration_ms": int((monotonic() - started) * 1000), **profile_info,
            })
            return result
        except Exception as exc:
            log_event("ERROR", "letterhead", f"letterhead.native.{action}.failed", "本机版头处理失败", {
                "request_id": request_id, "stage": action, "host_generation": generation,
                "duration_ms": int((monotonic() - started) * 1000),
                "error_code": error_code(exc), "error_type": type(exc).__name__,
            })
            raise

    def _inspect(self, snapshot, count):
        document = Document(BytesIO(flat_opc_to_docx(snapshot.read_verified(count))))
        detection = detect_letterhead(document)
        result = inspect_document_letterhead(document, detection)
        previous = []
        if result["exists"]:
            if not result["replaceable"] or not result["fields"]:
                raise LetterheadCommandError(_AMBIGUOUS)
            previous = _prefix(document, detection)
        children = document._element.body
        if len(children) <= len(previous) or children[len(previous)].tag != qn("w:p"):
            raise LetterheadCommandError(_AMBIGUOUS)
        self.inspection = (snapshot.identity, snapshot.revision, previous, _page_settings(document))
        return result

    def _prepare(self, bridge, context, request_id, body):
        if self.inspection is None or self.fragment is not None:
            raise LetterheadCommandError(_CHANGED)
        identity, revision, previous, settings = self.inspection
        if identity != body.get("document_identity") or revision != body.get("document_revision"):
            raise LetterheadCommandError(_CHANGED)
        command = bridge.letterhead_command(context, self.generation, request_id, identity, inspect=False)
        if command["source"] == "ribbon" and request_id != self.request_id:
            raise LetterheadCommandError(_CHANGED)
        payload = normalize_letterhead_request(command["letterhead"])
        if previous and not payload["replace_existing"]:
            raise LetterheadCommandError("WPS_LETTERHEAD_ALREADY_EXISTS")
        if payload["replace_existing"] and not previous:
            raise LetterheadCommandError(_CHANGED)
        # The only settings authority is the profile frozen by Control on submission.
        # Keep the destination's physical geometry; a letterhead never changes the page.
        format_config = command.get("format_config")
        rules, mark_format = None, None
        if format_config is not None:
            rules, page, features = load_rules_and_settings(execution_profile(format_config))
            settings = replace(settings, line_spacing_value=rules[5].line_spacing_pt or page.line_spacing_value)
            mark_format = {name: features["letterhead"][name] for name in (
                "mark_font_name", "mark_font_size_pt", "mark_color", "separator_color",
                "document_number_font_name", "document_number_font_size_pt", "signer_font_name", "signer_font_size_pt",
            )}
        self.request_id = request_id
        self.fragment = TemporaryDirectory(prefix="wps-head-")
        try:
            result = _fragment(Path(self.fragment.name) / "letterhead.docx", settings, payload,
                               rules=rules, mark_format=mark_format)
        except Exception:
            self.close()
            raise
        self.inspection = None
        return {**result, "previous": previous, "document_identity": identity, "document_revision": revision}, {
            "paragraph_count": len(result["paragraphs"]), "segment_count": len(result["font_runs"]),
            "config_provided": format_config is not None, "profile_style_count": len(rules or ()),
            "line_spacing_pt": settings.line_spacing_value, "separator_style": payload["separator_style"],
        }
