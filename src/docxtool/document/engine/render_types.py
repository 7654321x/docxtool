"""Renderer paragraph type mappings and flow groups."""

from __future__ import annotations

from docxtool.document.errors import ExportError


TYPE_TO_RULE_INDEX: dict[str, int] = {
    "title": 0,
    "title_cont": 0,
    "embedded_document_title": 0,
    "heading1": 1,
    "heading2": 2,
    "heading3": 3,
    "heading4": 4,
    "body": 5,
    "attachment": 5,
    "responsibility_line": 5,
    "key_value_line": 5,
    "dispatch_number": 5,
    "meeting_meta": 5,
    "meeting_title_meta": 12,
    "location_line": 12,
    "addressing": 10,
    "date_line": 11,
    "author_line": 12,
    "role_name": 13,
    "title2": 14,
    "sign_off": 15,
    "glossary_title": 0,
    "glossary_item": 16,
    "attachment_note": 17,
    "attachment_note_item": 18,
    "attachment_page_mark": 19,
    "attachment_title": 20,
    "attachment_body": 21,
    "note": 5,
    "list": 5,
    "list_item": 5,
    "quote": 5,
    "annotation": 5,
    "closing": 15,
    "sign_org": 22,
    "sign_date": 23,
    "number": 6,
    "letter": 7,
    "page_number": 8,
    "superscript": 9,
}

HEAD_TYPES_REQUIRING_GAP = ("title", "title_cont", "date_line", "meeting_title_meta", "location_line", "author_line", "role_name")
HEAD_GAP_FOLLOW_TYPES = ("body", "attachment_body", "heading1")
BODY_FLOW_TYPES = frozenset({
    "body",
    "heading1",
    "heading2",
    "heading3",
    "heading4",
    "title2",
    "responsibility_line",
    "key_value_line",
    "attachment_note",
    "attachment_note_item",
    "attachment_page_mark",
    "attachment_title",
    "attachment_body",
    "sign_org",
    "sign_date",
})
STRUCTURE_SENSITIVE_TYPES = frozenset({
    "title", "title_cont", "embedded_document_title",
    "heading1", "heading2", "heading3", "heading4",
    "attachment_note", "attachment_note_item", "attachment_page_mark",
    "attachment_title", "attachment_body", "sign_org", "sign_date",
})


def wps_format_role(type_id: str, evidence: list[str] | tuple[str, ...]) -> str:
    """Project shared recognition evidence identically in WPS preview and render."""
    return "closing" if type_id == "body" and "standalone-closing" in evidence else type_id


def rule_index_for_type(type_id: str) -> int:
    """查询样式规则行；未知文本类型立即中止渲染。"""
    try:
        return TYPE_TO_RULE_INDEX[type_id]
    except KeyError as exc:
        raise ExportError(f"RENDER_TYPE_UNSUPPORTED:{type_id}") from exc


def is_head_type_requiring_gap(type_id: str) -> bool:
    """判断头部类型是否影响后续留白；传入 type_id，返回布尔值。"""
    return type_id in HEAD_TYPES_REQUIRING_GAP


def is_head_gap_follow_type(type_id: str) -> bool:
    """判断类型是否可跟随头部留白；传入 type_id，返回布尔值。"""
    return type_id in HEAD_GAP_FOLLOW_TYPES


def is_body_flow_type(type_id: str) -> bool:
    """判断类型是否表示进入正文流；传入 type_id，返回布尔值。"""
    return type_id in BODY_FLOW_TYPES


def is_structure_sensitive_type(type_id: str) -> bool:
    """Return whether a render failure would corrupt established structure."""
    return type_id in STRUCTURE_SENSITIVE_TYPES
