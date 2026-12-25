"""Read-only full-document structure model for an imported official document.

The analyzer consumes final recognition and normalization results.  It never
mutates document objects, paragraph data, or OOXML nodes.  Its tree is an
internal diagnostic model: rendering continues to consume the existing final
paragraph types and layout policies.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
import re
from typing import Iterable

from docx.oxml.ns import qn


CONFIRMED_CONFIDENCE = 0.85
_ATTACHMENT_TITLE_RE = re.compile(r"^附件\s*(?:[:：]\s*)?([0-9一二三四五六七八九十]*)\s*[:：]?$" )


class BlockKind(str, Enum):
    FRONT_MATTER = "front_matter"
    TITLE = "title"
    BODY = "body"
    ATTACHMENT_NOTE = "attachment_note"
    SIGNATURE = "signature"
    ATTACHMENT_CONTENT = "attachment_content"
    UNKNOWN = "unknown"


class StructureNodeKind(str, Enum):
    """Semantic nodes used by the full-document structure tree."""

    DOCUMENT = "document"
    FRONT_MATTER = "front_matter"
    TITLE = "title"
    RECIPIENT = "recipient"
    BODY = "body"
    HEADING = "heading"
    CONTENT = "content"
    ATTACHMENT_NOTE = "attachment_note"
    SIGNATURE = "signature"
    SOURCE_NOTE = "source_note"
    EMBEDDED_DOCUMENT = "embedded_document"
    ATTACHMENT = "attachment"
    UNKNOWN = "unknown"


class ElementKind(str, Enum):
    LETTERHEAD_MARK = "letterhead_mark"
    DOCUMENT_NUMBER = "document_number"
    MEETING_METADATA = "meeting_metadata"
    EMBEDDED_DOCUMENT_TITLE = "embedded_document_title"
    SIGNER = "signer"
    LETTERHEAD_SEPARATOR = "letterhead_separator"
    DOCUMENT_TITLE = "document_title"
    TITLE_METADATA = "title_metadata"
    HEADING_1 = "heading_1"
    HEADING_2 = "heading_2"
    HEADING_3 = "heading_3"
    HEADING_4 = "heading_4"
    BODY_PARAGRAPH = "body_paragraph"
    LIST = "list"
    QUOTE = "quote"
    TABLE = "table"
    FIGURE = "figure"
    CAPTION = "caption"
    ATTACHMENT_NOTE_ITEM = "attachment_note_item"
    SIGNATURE_AGENCY = "signature_agency"
    SIGNATURE_DATE = "signature_date"
    NOTE = "note"
    ATTACHMENT_TITLE = "attachment_title"
    PAGE_BREAK = "page_break"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ElementRef:
    index: int
    kind: ElementKind
    confidence: float
    evidence: tuple[str, ...]
    source_index: int | None = None
    text: str = ""
    semantic_type_id: str = ""


@dataclass(frozen=True)
class BlockSpan:
    kind: BlockKind
    start_index: int
    end_index: int
    elements: tuple[ElementRef, ...]
    confidence: float
    evidence: tuple[str, ...]


@dataclass(frozen=True)
class TitleBlock:
    span: BlockSpan
    title_elements: tuple[ElementRef, ...]
    metadata_elements: tuple[ElementRef, ...]


@dataclass(frozen=True)
class BodyBlock:
    span: BlockSpan
    elements: tuple[ElementRef, ...]


@dataclass(frozen=True)
class AttachmentBlock:
    ordinal: int
    span: BlockSpan
    title_elements: tuple[ElementRef, ...]
    content_elements: tuple[ElementRef, ...]
    starts_after_page_break: bool


@dataclass(frozen=True)
class StructureNode:
    """One text-free semantic node in document order.

    ``element_indexes`` are directly owned by this node.  Container nodes own
    no elements; each document element is owned by exactly one node across the
    whole tree.  ``source_indexes`` are derived from those direct elements and
    remain index-only provenance.
    """

    node_id: str
    kind: StructureNodeKind
    element_indexes: tuple[int, ...]
    source_indexes: tuple[int, ...]
    confidence: float
    evidence: tuple[str, ...]
    children: tuple["StructureNode", ...] = ()
    heading_level: int | None = None


@dataclass(frozen=True)
class StructureIssue:
    """A non-mutating structural diagnostic without document text."""

    code: str
    element_indexes: tuple[int, ...]
    evidence: tuple[str, ...] = ()
    severity: str = "warning"


@dataclass(frozen=True)
class BoundaryRule:
    before: BlockKind
    after: BlockKind
    spacing_lines: int = 0
    page_break: bool = False


BOUNDARY_RULES = (
    BoundaryRule(BlockKind.FRONT_MATTER, BlockKind.TITLE, spacing_lines=2),
    BoundaryRule(BlockKind.TITLE, BlockKind.BODY, spacing_lines=1),
    BoundaryRule(BlockKind.BODY, BlockKind.ATTACHMENT_NOTE, spacing_lines=1),
    BoundaryRule(BlockKind.ATTACHMENT_NOTE, BlockKind.SIGNATURE, spacing_lines=3),
    BoundaryRule(BlockKind.BODY, BlockKind.SIGNATURE, spacing_lines=3),
    BoundaryRule(BlockKind.SIGNATURE, BlockKind.ATTACHMENT_CONTENT, page_break=True),
    BoundaryRule(BlockKind.ATTACHMENT_CONTENT, BlockKind.ATTACHMENT_CONTENT, page_break=True),
)


@dataclass(frozen=True)
class DocumentStructure:
    front_matter: BlockSpan | None
    title: TitleBlock | None
    body: BodyBlock | None
    attachment_note: BlockSpan | None
    signature: BlockSpan | None
    attachments: tuple[AttachmentBlock, ...]
    unknown: tuple[BlockSpan, ...]
    elements: tuple[ElementRef, ...]
    boundary_rules: tuple[BoundaryRule, ...] = BOUNDARY_RULES
    root: StructureNode | None = None
    issues: tuple[StructureIssue, ...] = ()
    model_version: str = "official-document-v1"


_STYLE_KINDS = {
    "DCT-LetterheadSpacer": ElementKind.LETTERHEAD_MARK,
    "DCT-LetterheadMark": ElementKind.LETTERHEAD_MARK,
    "DCT-DocumentNumber": ElementKind.DOCUMENT_NUMBER,
    "DCT-SignerLine": ElementKind.SIGNER,
    "DCT-LetterheadSeparator": ElementKind.LETTERHEAD_SEPARATOR,
}
_TYPE_KINDS = {
    "title": ElementKind.DOCUMENT_TITLE,
    "title_cont": ElementKind.DOCUMENT_TITLE,
    "dispatch_number": ElementKind.DOCUMENT_NUMBER,
    "meeting_meta": ElementKind.MEETING_METADATA,
    "embedded_document_title": ElementKind.EMBEDDED_DOCUMENT_TITLE,
    "heading1": ElementKind.HEADING_1,
    "heading2": ElementKind.HEADING_2,
    "heading3": ElementKind.HEADING_3,
    "heading4": ElementKind.HEADING_4,
    "body": ElementKind.BODY_PARAGRAPH,
    "attachment_body": ElementKind.BODY_PARAGRAPH,
    "addressing": ElementKind.BODY_PARAGRAPH,
    "responsibility_line": ElementKind.BODY_PARAGRAPH,
    "list": ElementKind.LIST,
    "list_item": ElementKind.LIST,
    "quote": ElementKind.QUOTE,
    "attachment_note": ElementKind.ATTACHMENT_NOTE_ITEM,
    "attachment_note_item": ElementKind.ATTACHMENT_NOTE_ITEM,
    "sign_org": ElementKind.SIGNATURE_AGENCY,
    "sign_date": ElementKind.SIGNATURE_DATE,
    "note": ElementKind.NOTE,
    "annotation": ElementKind.NOTE,
    "attachment_page_mark": ElementKind.ATTACHMENT_TITLE,
    "attachment_title": ElementKind.ATTACHMENT_TITLE,
    "__table__": ElementKind.TABLE,
    "__image__": ElementKind.FIGURE,
    "__object_caption__": ElementKind.CAPTION,
}
_TITLE_METADATA_TYPES = {"author_line", "role_name", "date_line", "meeting_title_meta", "title2", "meeting_line", "location_line"}


def analyze_document_structure(document_data) -> DocumentStructure:
    """Build a deterministic, read-only structure from ``DocumentData``."""

    elements = _collect_elements(document_data.paragraphs)
    elements = _label_protected_attachment_titles(elements, document_data.paragraphs)
    labels = [BlockKind.UNKNOWN for _ in elements]

    front_range = _front_matter_range(elements)
    if front_range:
        _label(labels, *front_range, BlockKind.FRONT_MATTER)

    attachment_starts = _attachment_starts(elements)
    first_attachment = attachment_starts[0] if attachment_starts else len(elements)
    signature_range = _signature_range(elements, first_attachment)
    note_range = _attachment_note_range(elements, signature_range, first_attachment)
    title_range = _title_range(elements, front_range, note_range, signature_range, first_attachment)

    if title_range:
        _label(labels, *title_range, BlockKind.TITLE)
    if note_range:
        _label(labels, *note_range, BlockKind.ATTACHMENT_NOTE)
    if signature_range:
        _label(labels, *signature_range, BlockKind.SIGNATURE)

    attachments = _label_attachments(elements, labels, attachment_starts)
    body_start = title_range[1] if title_range else (front_range[1] if front_range else 0)
    body_end = min(
        [value[0] for value in (note_range, signature_range) if value] + [first_attachment]
    )
    body_indexes = [
        index for index in range(body_start, body_end)
        if labels[index] == BlockKind.UNKNOWN and elements[index].kind != ElementKind.PAGE_BREAK
    ]
    if body_indexes:
        _label(labels, min(body_indexes), max(body_indexes) + 1, BlockKind.BODY, only_unknown=True)
        for index in range(min(body_indexes), max(body_indexes) + 1):
            if labels[index] == BlockKind.UNKNOWN and elements[index].kind == ElementKind.PAGE_BREAK:
                labels[index] = BlockKind.BODY

    spans = _spans(elements, labels)
    front = _single_span(spans, BlockKind.FRONT_MATTER)
    title_span = _single_span(spans, BlockKind.TITLE)
    body_span = _single_span(spans, BlockKind.BODY)
    note_span = _single_span(spans, BlockKind.ATTACHMENT_NOTE)
    signature = _single_span(spans, BlockKind.SIGNATURE)
    title = None
    if title_span:
        title = TitleBlock(
            title_span,
            tuple(item for item in title_span.elements if item.kind == ElementKind.DOCUMENT_TITLE),
            tuple(item for item in title_span.elements if item.kind == ElementKind.TITLE_METADATA),
        )
    root, issues = _build_structure_tree(elements, labels, tuple(attachments))
    structure = DocumentStructure(
        front,
        title,
        BodyBlock(body_span, body_span.elements) if body_span else None,
        note_span,
        signature,
        tuple(attachments),
        tuple(span for span in spans if span.kind == BlockKind.UNKNOWN),
        elements,
        root=root,
        issues=issues,
    )
    validate_document_structure(structure, len(elements))
    return structure


def validate_document_structure(structure: DocumentStructure, element_count: int) -> None:
    """Validate ordering, coverage, and non-overlap of top-level spans."""

    spans = _all_spans(structure)
    previous_end = 0
    covered: list[int] = []
    for span in sorted(spans, key=lambda item: item.start_index):
        if not 0 <= span.start_index < span.end_index <= element_count:
            raise ValueError(f"invalid document structure span: {span}")
        if span.start_index < previous_end:
            raise ValueError(f"overlapping document structure span: {span}")
        if tuple(item.index for item in span.elements) != tuple(range(span.start_index, span.end_index)):
            raise ValueError(f"non-contiguous document structure span: {span}")
        covered.extend(range(span.start_index, span.end_index))
        previous_end = span.end_index
    if sorted(covered) != list(range(element_count)):
        raise ValueError("document structure does not account for every element")
    if structure.root is not None:
        _validate_structure_tree(structure, element_count)


@dataclass
class _NodeBuilder:
    node_id: str
    kind: StructureNodeKind
    element_indexes: list[int]
    children: list["_NodeBuilder"]
    heading_level: int | None = None


_HEADING_LEVELS = {
    ElementKind.HEADING_1: 1,
    ElementKind.HEADING_2: 2,
    ElementKind.HEADING_3: 3,
    ElementKind.HEADING_4: 4,
}
_TREE_ORDER = {
    StructureNodeKind.FRONT_MATTER: 10,
    StructureNodeKind.TITLE: 20,
    StructureNodeKind.RECIPIENT: 30,
    StructureNodeKind.BODY: 40,
    StructureNodeKind.ATTACHMENT_NOTE: 50,
    StructureNodeKind.SIGNATURE: 60,
    StructureNodeKind.SOURCE_NOTE: 70,
    StructureNodeKind.EMBEDDED_DOCUMENT: 80,
    StructureNodeKind.ATTACHMENT: 90,
}


def _build_structure_tree(
    elements: tuple[ElementRef, ...],
    labels: list[BlockKind],
    attachments: tuple[AttachmentBlock, ...],
) -> tuple[StructureNode, tuple[StructureIssue, ...]]:
    """Build the canonical full-document tree without changing source order."""

    attachment_indexes = {
        element.index
        for attachment in attachments
        for element in attachment.span.elements
    }
    groups: list[tuple[StructureNodeKind, list[int]]] = []
    for index, element in enumerate(elements):
        kind = _tree_kind_for_element(
            index,
            element,
            labels[index],
            attachment_indexes,
        )
        if groups and groups[-1][0] == kind:
            groups[-1][1].append(index)
        else:
            groups.append((kind, [index]))

    issues: list[StructureIssue] = []
    children: list[StructureNode] = []
    for kind, indexes in groups:
        if kind == StructureNodeKind.BODY:
            node = _build_body_node(elements, indexes, issues)
        else:
            node = _freeze_node(
                _NodeBuilder(
                    f"{kind.value}:{indexes[0]}",
                    kind,
                    indexes,
                    [],
                ),
                elements,
            )
        children.append(node)
        if kind == StructureNodeKind.UNKNOWN:
            issues.append(
                StructureIssue(
                    "STRUCTURE_UNKNOWN_CONTENT",
                    tuple(indexes),
                    ("unclassified-content",),
                )
            )

    _append_top_level_order_issues(children, issues)
    root = _freeze_node(
        _NodeBuilder("document", StructureNodeKind.DOCUMENT, [], []),
        elements,
        children=tuple(children),
    )
    return root, tuple(issues)


def _tree_kind_for_element(
    index: int,
    element: ElementRef,
    label: BlockKind,
    attachment_indexes: set[int],
) -> StructureNodeKind:
    if index in attachment_indexes:
        return StructureNodeKind.ATTACHMENT
    if element.semantic_type_id == "recipient":
        return StructureNodeKind.RECIPIENT
    if element.semantic_type_id == "source_note":
        return StructureNodeKind.SOURCE_NOTE
    if element.semantic_type_id == "embedded_document_title":
        return StructureNodeKind.EMBEDDED_DOCUMENT
    if label == BlockKind.FRONT_MATTER:
        return StructureNodeKind.FRONT_MATTER
    if label == BlockKind.TITLE:
        return StructureNodeKind.TITLE
    if label == BlockKind.ATTACHMENT_NOTE:
        return StructureNodeKind.ATTACHMENT_NOTE
    if label == BlockKind.SIGNATURE:
        return StructureNodeKind.SIGNATURE
    if label == BlockKind.BODY:
        return StructureNodeKind.BODY
    if element.kind == ElementKind.UNKNOWN:
        return StructureNodeKind.UNKNOWN
    return StructureNodeKind.UNKNOWN


def _build_body_node(
    elements: tuple[ElementRef, ...],
    indexes: list[int],
    issues: list[StructureIssue],
) -> StructureNode:
    builder = _NodeBuilder(
        f"body:{indexes[0]}",
        StructureNodeKind.BODY,
        [],
        [],
    )
    heading_stack: list[_NodeBuilder] = []
    pending_content: list[int] = []

    def current_parent() -> _NodeBuilder:
        return heading_stack[-1] if heading_stack else builder

    def flush_content() -> None:
        if not pending_content:
            return
        current_parent().children.append(
            _NodeBuilder(
                f"content:{pending_content[0]}",
                StructureNodeKind.CONTENT,
                list(pending_content),
                [],
            )
        )
        pending_content.clear()

    for index in indexes:
        if elements[index].kind == ElementKind.UNKNOWN:
            flush_content()
            current_parent().children.append(
                _NodeBuilder(
                    f"unknown:{index}",
                    StructureNodeKind.UNKNOWN,
                    [index],
                    [],
                )
            )
            issues.append(
                StructureIssue(
                    "STRUCTURE_UNKNOWN_CONTENT",
                    (index,),
                    ("unclassified-content",),
                )
            )
            continue
        level = _HEADING_LEVELS.get(elements[index].kind)
        if level is None:
            pending_content.append(index)
            continue

        flush_content()
        while heading_stack and heading_stack[-1].heading_level >= level:
            heading_stack.pop()
        parent = heading_stack[-1] if heading_stack else None
        if parent is None and level > 1:
            issues.append(
                StructureIssue(
                    "HEADING_PARENT_MISSING",
                    (index,),
                    (f"heading-level:{level}", "parent-level:0"),
                )
            )
        elif parent is not None and level > parent.heading_level + 1:
            issues.append(
                StructureIssue(
                    "HEADING_LEVEL_JUMP",
                    (index,),
                    (
                        f"heading-level:{level}",
                        f"parent-level:{parent.heading_level}",
                    ),
                )
            )
        heading = _NodeBuilder(
            f"heading:{index}",
            StructureNodeKind.HEADING,
            [index],
            [],
            level,
        )
        (parent or builder).children.append(heading)
        heading_stack.append(heading)

    flush_content()
    return _freeze_node(builder, elements)


def _freeze_node(
    builder: _NodeBuilder,
    elements: tuple[ElementRef, ...],
    *,
    children: tuple[StructureNode, ...] | None = None,
) -> StructureNode:
    frozen_children = (
        children
        if children is not None
        else tuple(_freeze_node(child, elements) for child in builder.children)
    )
    direct_elements = tuple(elements[index] for index in builder.element_indexes)
    child_confidences = [child.confidence for child in frozen_children]
    confidence_values = [item.confidence for item in direct_elements] + child_confidences
    confidence = min(confidence_values) if confidence_values else 1.0
    evidence = tuple(
        dict.fromkeys(
            value
            for item in direct_elements
            for value in item.evidence
        )
    )
    if not evidence:
        evidence = (f"node:{builder.kind.value}",)
    return StructureNode(
        builder.node_id,
        builder.kind,
        tuple(builder.element_indexes),
        _source_indexes(direct_elements),
        confidence,
        evidence,
        frozen_children,
        builder.heading_level,
    )


def _source_indexes(elements: Iterable[ElementRef]) -> tuple[int, ...]:
    return tuple(
        dict.fromkeys(
            element.source_index
            for element in elements
            if element.source_index is not None
        )
    )


def _append_top_level_order_issues(
    children: list[StructureNode],
    issues: list[StructureIssue],
) -> None:
    previous_rank = 0
    for child in children:
        rank = _TREE_ORDER.get(child.kind)
        if rank is None:
            continue
        indexes = _node_element_indexes(child)
        if rank < previous_rank:
            issues.append(
                StructureIssue(
                    "STRUCTURE_TOP_LEVEL_ORDER_UNEXPECTED",
                    indexes,
                    (f"node-kind:{child.kind.value}",),
                )
            )
        previous_rank = max(previous_rank, rank)


def _node_element_indexes(node: StructureNode) -> tuple[int, ...]:
    indexes = list(node.element_indexes)
    for child in node.children:
        indexes.extend(_node_element_indexes(child))
    return tuple(indexes)


def iter_structure_nodes(structure: DocumentStructure) -> Iterable[StructureNode]:
    """Yield all structure nodes in deterministic tree order."""

    if structure.root is None:
        return
    stack = [structure.root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.children))


def structure_statistics(structure: DocumentStructure) -> dict[str, int | str]:
    """Return a text-free summary for lifecycle logging."""

    nodes = tuple(iter_structure_nodes(structure))
    return {
        "structure_node_count": len(nodes),
        "heading_count": sum(node.kind == StructureNodeKind.HEADING for node in nodes),
        "attachment_count": len(structure.attachments),
        "structure_issue_count": len(structure.issues),
        "structure_issue_codes": ",".join(
            sorted({issue.code for issue in structure.issues})
        ),
    }


def _validate_structure_tree(structure: DocumentStructure, element_count: int) -> None:
    root = structure.root
    if root is None:
        return
    if root.kind != StructureNodeKind.DOCUMENT:
        raise ValueError("document structure root must be a document node")
    if root.element_indexes:
        raise ValueError("document structure root cannot own elements")

    node_ids: set[str] = set()

    def visit(node: StructureNode) -> list[int]:
        if not node.node_id or node.node_id in node_ids:
            raise ValueError("document structure node ids must be unique")
        node_ids.add(node.node_id)
        direct_indexes = list(node.element_indexes)
        if direct_indexes != sorted(direct_indexes):
            raise ValueError("document structure node indexes must be sorted")
        if any(index < 0 or index >= element_count for index in direct_indexes):
            raise ValueError("document structure node index is out of range")
        expected_sources = _source_indexes(
            structure.elements[index] for index in direct_indexes
        )
        if node.source_indexes != expected_sources:
            raise ValueError("document structure node sources do not match elements")
        if node.kind == StructureNodeKind.HEADING:
            if node.heading_level not in {1, 2, 3, 4}:
                raise ValueError("heading node has an invalid level")
        elif node.heading_level is not None:
            raise ValueError("only heading nodes may define a heading level")

        ordered = list(direct_indexes)
        for child in node.children:
            ordered.extend(visit(child))
        return ordered

    if visit(root) != list(range(element_count)):
        raise ValueError("document structure tree does not preserve element order")
    for issue in structure.issues:
        if any(index < 0 or index >= element_count for index in issue.element_indexes):
            raise ValueError("document structure issue index is out of range")


def _collect_elements(paragraphs: Iterable) -> tuple[ElementRef, ...]:
    pending: list[
        tuple[ElementKind, float, tuple[str, ...], int | None, str, str]
    ] = []
    for source_index, paragraph in enumerate(paragraphs):
        if _has_page_break_before(paragraph):
            pending.append(
                (
                    ElementKind.PAGE_BREAK,
                    0.98,
                    ("ooxml:pageBreakBefore",),
                    source_index,
                    "",
                    "",
                )
            )
        elif _has_inline_page_break(paragraph):
            pending.append(
                (
                    ElementKind.PAGE_BREAK,
                    0.98,
                    ("inline:w:br-page",),
                    source_index,
                    "",
                    "",
                )
            )
        kind, confidence, evidence, _, text = _classify_element(paragraph, source_index)
        pending.append(
            (
                kind,
                confidence,
                evidence,
                source_index,
                text,
                _semantic_type_id(paragraph),
            )
        )
        if _section_break_starts_new_page(paragraph):
            pending.append(
                (
                    ElementKind.PAGE_BREAK,
                    0.95,
                    ("ooxml:sectPr",),
                    source_index,
                    "",
                    "",
                )
            )
    return tuple(
        ElementRef(index, kind, confidence, evidence, source_index, text, semantic_type_id)
        for index, (
            kind,
            confidence,
            evidence,
            source_index,
            text,
            semantic_type_id,
        ) in enumerate(pending)
    )


def _semantic_type_id(paragraph) -> str:
    """Return the final recognition type without collapsing compatibility IDs."""

    meta = getattr(paragraph, "meta", {}) or {}
    for key in ("recognized_type", "recognition_type", "final_type"):
        value = meta.get(key)
        if hasattr(value, "value"):
            value = value.value
        if isinstance(value, str) and value.strip():
            return value.strip()
    value = getattr(paragraph, "type_id", "") or ""
    return str(value).strip()


def _classify_element(paragraph, source_index: int):
    type_id = str(getattr(paragraph, "type_id", "") or "")
    text = str(getattr(paragraph, "original_text", "") or getattr(paragraph, "text", "") or "").strip()
    style_id = _paragraph_style_id(paragraph)
    if type_id == "__letterhead__":
        kind = _STYLE_KINDS.get(style_id, ElementKind.UNKNOWN)
        confidence = 0.99 if kind != ElementKind.UNKNOWN else 0.45
        return kind, confidence, ("type:__letterhead__", f"style:{style_id or 'unknown'}"), source_index, text
    if type_id in _TITLE_METADATA_TYPES:
        return ElementKind.TITLE_METADATA, 0.9, (f"type:{type_id}", "position:title-area"), source_index, text
    kind = _TYPE_KINDS.get(type_id, ElementKind.UNKNOWN)
    confidence = 0.95 if kind != ElementKind.UNKNOWN else 0.4
    evidence = (f"type:{type_id or 'unknown'}",)
    return kind, confidence, evidence, source_index, text


def _paragraph_style_id(paragraph) -> str:
    meta = getattr(paragraph, "meta", {}) or {}
    xml_holder = meta.get("paragraph_xml")
    element = _xml_element(xml_holder)
    if element is None:
        return ""
    style = element.find("./" + qn("w:pPr") + "/" + qn("w:pStyle"))
    return style.get(qn("w:val"), "") if style is not None else ""


def _has_inline_page_break(paragraph) -> bool:
    return any(getattr(token, "kind", "") == "page_break" for token in getattr(paragraph, "inline_tokens", ()))


def _has_page_break_before(paragraph) -> bool:
    meta = getattr(paragraph, "meta", {}) or {}
    if meta.get("page_break_before"):
        return True
    xml_holder = meta.get("paragraph_xml")
    element = _xml_element(xml_holder)
    return element is not None and element.find("./" + qn("w:pPr") + "/" + qn("w:pageBreakBefore")) is not None


def _xml_element(holder):
    element = getattr(holder, "_p", None)
    return element if element is not None else getattr(holder, "_element", None)


def _section_break_starts_new_page(paragraph) -> bool:
    """Return whether a paragraph section break is an actual page boundary."""

    sect_pr = (getattr(paragraph, "meta", {}) or {}).get("sectPr")
    if sect_pr is None:
        return False
    find = getattr(sect_pr, "find", None)
    if not callable(find):
        return False
    section_type = find(qn("w:type"))
    if section_type is None:
        # OOXML defaults a section break without w:type to nextPage.
        return True
    return section_type.get(qn("w:val"), "") in {"nextPage", "evenPage", "oddPage"}


def _front_matter_range(elements):
    allowed = {
        ElementKind.LETTERHEAD_MARK,
        ElementKind.DOCUMENT_NUMBER,
        ElementKind.SIGNER,
        ElementKind.LETTERHEAD_SEPARATOR,
    }
    indexes = [item.index for item in elements if item.kind in allowed]
    if not indexes or indexes[0] > 4:
        return None
    separator = next((index for index in indexes if elements[index].kind == ElementKind.LETTERHEAD_SEPARATOR), None)
    if separator is None:
        return None
    start = indexes[0]
    if any(elements[index].kind not in allowed for index in range(start, separator + 1)):
        return None
    return start, separator + 1


def _title_range(elements, front_range, note_range, signature_range, first_attachment):
    start_at = front_range[1] if front_range else 0
    limit = min([value[0] for value in (note_range, signature_range) if value] + [first_attachment])
    title_indexes = [
        index for index in range(start_at, limit)
        if elements[index].kind == ElementKind.DOCUMENT_TITLE
    ]
    if not title_indexes:
        return None
    start, end = min(title_indexes), max(title_indexes) + 1
    while end < limit and elements[end].kind == ElementKind.TITLE_METADATA:
        end += 1
    return start, end


def _signature_range(elements, limit):
    for index in range(limit - 2, -1, -1):
        if elements[index].kind != ElementKind.SIGNATURE_AGENCY:
            continue
        cursor = index + 1
        while cursor < limit and elements[cursor].kind == ElementKind.NOTE:
            cursor += 1
        if cursor < limit and elements[cursor].kind == ElementKind.SIGNATURE_DATE:
            end = cursor + 1
            while end < limit and elements[end].kind == ElementKind.NOTE:
                end += 1
            return index, end
    return None


def _attachment_note_range(elements, signature_range, first_attachment):
    limit = signature_range[0] if signature_range else first_attachment
    indexes = [
        index for index in range(limit)
        if elements[index].kind == ElementKind.ATTACHMENT_NOTE_ITEM
    ]
    if not indexes:
        return None
    start = indexes[-1]
    while start > 0 and elements[start - 1].kind == ElementKind.ATTACHMENT_NOTE_ITEM:
        start -= 1
    end = indexes[-1] + 1
    if any(elements[index].kind != ElementKind.ATTACHMENT_NOTE_ITEM for index in range(start, end)):
        return None
    return start, end


_ATTACHMENT_DIRECTORY_ITEM_RE = re.compile(r"^(?:附件\s*[:：]\s*)?([1-9][0-9]*)\s*[.．、]\s*(\S.*)$")
_PROTECTED_ATTACHMENT_TITLE_RE = re.compile(r"^附件\s*([1-9][0-9]*)\s*[:：]\s*(\S.*)$")
PROTECTED_ATTACHMENT_TITLE_EVIDENCE = "structure:directory-confirmed-protected-attachment"
_DIRECTORY_ATTACHMENT_START = "structure:directory-confirmed-attachment-start"


def _label_protected_attachment_titles(elements, paragraphs):
    """Expose an evidenced attachment heading without treating the graphic as writable text."""
    existing_starts = _attachment_starts(elements)
    first = existing_starts[0] if existing_starts else next((
        index for index, item in enumerate(elements[:-1])
        if item.kind == ElementKind.ATTACHMENT_TITLE and _attachment_ordinal(item, 0)
    ), len(elements))
    if first == len(elements):
        return elements
    declared = {}
    conflicts = set()
    for item in elements[:first]:
        if item.kind != ElementKind.ATTACHMENT_NOTE_ITEM:
            continue
        match = _ATTACHMENT_DIRECTORY_ITEM_RE.fullmatch(item.text)
        if match:
            number, title = int(match[1]), re.sub(r"\s+", "", match[2])
            if number in declared and declared[number] != title:
                conflicts.add(number)
            declared[number] = title
    if not declared:
        return elements
    in_document = {_attachment_ordinal(elements[start + 1], 0) for start in existing_starts}
    accepted = 0
    output = list(elements)
    if not existing_starts:
        # A plain first attachment may not have been paginated yet. Its
        # numbered marker and the following catalogue title establish the boundary.
        marker = elements[first]
        ordinal = _attachment_ordinal(marker, 0)
        next_title = re.sub(r"\s+", "", elements[first + 1].text).strip().rstrip("。")
        if ordinal in conflicts or not next_title or declared.get(ordinal) != next_title:
            return elements
        output[first] = replace(marker, evidence=(*marker.evidence, _DIRECTORY_ATTACHMENT_START))
        accepted = ordinal
        in_document.add(ordinal)
    for index, item in enumerate(elements[first + 1:], first + 1):
        if item.kind == ElementKind.ATTACHMENT_TITLE:
            accepted = max(accepted, _attachment_ordinal(item, 0))
        if item.kind != ElementKind.FIGURE or item.source_index is None:
            continue
        paragraph = paragraphs[item.source_index]
        holder = (getattr(paragraph, "meta", {}) or {}).get("image_xml")
        headline = str(getattr(holder, "text", "") or "").strip()
        match = _PROTECTED_ATTACHMENT_TITLE_RE.fullmatch(headline)
        if not match:
            continue
        number = int(match[1])
        title = declared.get(number)
        if not title or number <= accepted or number in in_document or number in conflicts:
            continue
        visible_title = re.sub(r"\s+", "", match[2]).rstrip("。")
        suffix = visible_title[len(title):] if visible_title.startswith(title) else None
        if suffix is None or (suffix and suffix[0] not in "与及（("):
            continue
        output[index] = replace(
            item, kind=ElementKind.ATTACHMENT_TITLE, confidence=0.95,
            evidence=(*item.evidence, PROTECTED_ATTACHMENT_TITLE_EVIDENCE),
            text=headline, semantic_type_id="attachment_page_mark",
        )
        accepted = number
    return tuple(output)


def _attachment_starts(elements):
    starts = []
    for index, item in enumerate(elements):
        if item.kind != ElementKind.ATTACHMENT_TITLE:
            continue
        previous = index - 1
        if previous >= 0 and elements[previous].kind == ElementKind.PAGE_BREAK:
            starts.append(previous)
        elif PROTECTED_ATTACHMENT_TITLE_EVIDENCE in item.evidence or _DIRECTORY_ATTACHMENT_START in item.evidence:
            starts.append(index)
    return starts


def _label_attachments(elements, labels, starts):
    result = []
    for position, start in enumerate(starts):
        end = starts[position + 1] if position + 1 < len(starts) else len(elements)
        _label(labels, start, end, BlockKind.ATTACHMENT_CONTENT)
        span = _make_span(BlockKind.ATTACHMENT_CONTENT, elements, start, end)
        titles = tuple(item for item in span.elements if item.kind == ElementKind.ATTACHMENT_TITLE)
        ordinal = _attachment_ordinal(titles[0], position + 1) if titles else position + 1
        result.append(
            AttachmentBlock(
                ordinal,
                span,
                titles,
                tuple(item for item in span.elements if item.kind not in {ElementKind.PAGE_BREAK, ElementKind.ATTACHMENT_TITLE}),
                elements[start].kind == ElementKind.PAGE_BREAK,
            )
        )
    return result


def _attachment_ordinal(element, fallback):
    pattern = (_PROTECTED_ATTACHMENT_TITLE_RE if PROTECTED_ATTACHMENT_TITLE_EVIDENCE in element.evidence
               else _ATTACHMENT_TITLE_RE)
    match = pattern.fullmatch(element.text.strip())
    if not match or not match.group(1):
        return fallback
    value = match.group(1)
    if value.isdigit():
        return int(value)
    digits = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
    if value == "十":
        return 10
    if "十" in value:
        left, right = value.split("十", 1)
        return digits.get(left, 1) * 10 + digits.get(right, 0)
    return digits.get(value, fallback)


def _label(labels, start, end, kind, *, only_unknown=False):
    for index in range(start, end):
        if not only_unknown or labels[index] == BlockKind.UNKNOWN:
            labels[index] = kind


def _spans(elements, labels):
    if not elements:
        return []
    spans = []
    start = 0
    for index in range(1, len(elements) + 1):
        if index == len(elements) or labels[index] != labels[start]:
            spans.append(_make_span(labels[start], elements, start, index))
            start = index
    return spans

def _make_span(kind, elements, start, end):
    items = tuple(elements[start:end])
    confidence = min((item.confidence for item in items), default=0.0)
    evidence = tuple(dict.fromkeys(value for item in items for value in item.evidence))
    return BlockSpan(kind, start, end, items, confidence, evidence)


def _single_span(spans, kind):
    matches = [span for span in spans if span.kind == kind]
    if len(matches) > 1:
        raise ValueError(f"non-contiguous {kind.value} block")
    return matches[0] if matches else None


def _all_spans(structure):
    spans = []
    for value in (structure.front_matter, structure.title.span if structure.title else None,
                  structure.body.span if structure.body else None, structure.attachment_note,
                  structure.signature):
        if value:
            spans.append(value)
    spans.extend(item.span for item in structure.attachments)
    spans.extend(structure.unknown)
    return spans
