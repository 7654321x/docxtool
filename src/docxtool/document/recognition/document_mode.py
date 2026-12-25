"""Shared document-mode and small structural evidence helpers."""

from __future__ import annotations

from ..text.title_shapes import (
    REPORT_DOCUMENT_TITLE_MARKERS as _REPORT_DOCUMENT_TITLE_MARKERS,
    contains_document_type_keyword,
    has_title_shape,
)

REPORT_DOCUMENT_TITLE_MARKERS = _REPORT_DOCUMENT_TITLE_MARKERS


def has_title_keyword(text: str) -> bool:
    """传入标题候选文本，返回是否包含旧 scorer 使用的强标题关键词。"""
    return has_title_shape(text)


def has_doc_type_keyword(text: str) -> bool:
    """传入文首标题文本，返回是否包含可支撑职务姓名行的文种关键词。"""
    return contains_document_type_keyword(text)
