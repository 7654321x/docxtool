"""Logical source-span planning for physical-to-logical segmentation."""

from __future__ import annotations

from typing import Callable, List, Optional, Tuple

from docxtool.document.text.inline_tokens import inline_tokens_text
from docxtool.document.models import InlineToken, ParagraphFeatures
from docxtool.document.models import DocumentMode
from docxtool.document.segmentation import partition as partition_module
from docxtool.document.segmentation.continuations import (
    should_merge_body_continuation,
)
from docxtool.document.text.source_locator import (
    assign_segment_ordinals,
    build_segment_features,
    build_unresolved_empty_segment_features,
    source_line_spans,
)


LogicalSpanPlan = partition_module.LogicalSpanPlan


def build_logical_span_plan(
    source: str,
    source_spans: list[Tuple[int, int]],
    *,
    document_mode: DocumentMode = DocumentMode.UNKNOWN,
    body_region_started: bool,
    has_structural_inline: bool,
    has_page_break: bool,
    structural_preservation: bool,
    split_inline_heading_body_enabled: bool,
    following_text: str,
    features: Optional[ParagraphFeatures],
    source_starts_body_region_func: Callable[[str], bool],
    split_inline_heading_body_spans_func: Callable[..., list[Tuple[int, int]]],
    validate_numbered_heading_body_split_func: Callable[..., None],
    should_split_structural_line_breaks_func: Callable[[list[str], str], bool],
    split_structural_tail_after_numbered_heading_func: Callable[[str, list[Tuple[int, int]], str], list[Tuple[int, int]]],
    validate_source_span_partition_func: Callable[[str, list[Tuple[int, int]]], None],
    split_standalone_addressing_spans_func: Optional[
        Callable[[str, list[Tuple[int, int]]], list[Tuple[int, int]]]
    ] = None,
) -> LogicalSpanPlan:
    """兼容旧入口，转发 source span 与 token 保留计划构建。"""
    return partition_module.build_logical_span_plan(
        source,
        source_spans,
        document_mode=document_mode,
        body_region_started=body_region_started,
        has_structural_inline=has_structural_inline,
        has_page_break=has_page_break,
        structural_preservation=structural_preservation,
        split_inline_heading_body_enabled=split_inline_heading_body_enabled,
        following_text=following_text,
        features=features,
        source_starts_body_region_func=source_starts_body_region_func,
        split_inline_heading_body_spans_func=split_inline_heading_body_spans_func,
        validate_numbered_heading_body_split_func=(
            validate_numbered_heading_body_split_func
        ),
        should_split_structural_line_breaks_func=(
            should_split_structural_line_breaks_func
        ),
        split_structural_tail_after_numbered_heading_func=(
            split_structural_tail_after_numbered_heading_func
        ),
        validate_source_span_partition_func=validate_source_span_partition_func,
        split_standalone_addressing_spans_func=(
            split_standalone_addressing_spans_func
        ),
    )


def _inline_tokens_for_source_span(
    tokens: list[InlineToken],
    source: str,
    start: int,
    end: int,
) -> list[InlineToken]:
    """按 source 坐标截取一个逻辑段的行内 token。"""
    result: list[InlineToken] = []
    position = 0
    for token in tokens:
        if token.kind == "text":
            token_start = position
            token_end = token_start + len(token.text)
            overlap_start = max(start, token_start)
            overlap_end = min(end, token_end)
            if overlap_start < overlap_end:
                result.append(InlineToken(
                    "text",
                    token.text[overlap_start - token_start:overlap_end - token_start],
                ))
            position = token_end
            continue
        if token.kind in {"tab", "line_break"}:
            token_start = position
            position += 1
            if start <= token_start and position <= end:
                result.append(InlineToken(token.kind))
            continue
        if token.kind == "page_break" and start <= position < end:
            result.append(InlineToken(token.kind))

    if inline_tokens_text(result) != source[start:end]:
        raise ValueError("逻辑段行内 token 与 source span 不一致")
    return result


def build_logical_lines(
    raw_blocks: List[tuple],
    *,
    document_mode: DocumentMode = DocumentMode.UNKNOWN,
    strict_preservation: bool,
    structural_preservation: bool,
    split_inline_heading_body_enabled: bool,
    normalize_text_func: Callable[[str], str],
    source_starts_body_region_func: Callable[[str], bool],
    split_inline_heading_body_spans_func: Callable[..., list[Tuple[int, int]]],
    validate_numbered_heading_body_split_func: Callable[..., None],
    should_split_structural_line_breaks_func: Callable[[list[str], str], bool],
    split_structural_tail_after_numbered_heading_func: Callable[[str, list[Tuple[int, int]], str], list[Tuple[int, int]]],
    validate_source_span_partition_func: Callable[[str, list[Tuple[int, int]]], None],
    detect_numbering_prefix_func: Callable[[str], str],
    inline_lead_bold_func: Callable[[str, int, int, ParagraphFeatures], bool],
    split_standalone_addressing_spans_func: Optional[
        Callable[[str, list[Tuple[int, int]]], list[Tuple[int, int]]]
    ] = None,
    split_terminal_signature_spans_func: Optional[
        Callable[[str, list[Tuple[int, int]]], list[Tuple[int, int]]]
    ] = None,
) -> List[tuple]:
    """将物理 body 块原样转换为逻辑行元组。

    传入 Reader 生成的物理块、既有处理模式开关和当前请求对应的文本规范化
    回调。返回的 tuple 布局、遍历顺序、source span 与 inline token 保留策略
    均与原 ``DocxImporter.load()`` 一致。本函数只划定逻辑边界，不进行段落
    分类、状态迁移、尾部整理或文字重排。
    """
    flat_lines: List[tuple] = []
    body_region_started = False
    for block_index, block in enumerate(raw_blocks):
        if block[0] != "paragraph":
            flat_lines.append(block)
            continue
        _, paragraph, paragraph_features, inline_tokens, sect_pr = block
        source = paragraph_features.source_physical_text
        spans_from_lines = source_line_spans(source)
        has_structural_inline = any(
            token.kind in {"tab", "line_break", "page_break"}
            for token in inline_tokens
        )
        has_page_break = any(token.kind == "page_break" for token in inline_tokens)
        body_continuation_from_previous = False
        if block_index > 0 and raw_blocks[block_index - 1][0] == "paragraph":
            previous = raw_blocks[block_index - 1]
            previous_features = previous[2]
            previous_tokens = previous[3]
            boundary_between = bool(
                previous[4] is not None
                or paragraph_features.page_break_before
                or any(token.kind == "page_break" for token in previous_tokens)
                or has_page_break
            )
            body_continuation_from_previous = should_merge_body_continuation(
                previous_features,
                paragraph_features,
                boundary_between=boundary_between,
            )

        if strict_preservation:
            raw_text = inline_tokens_text(inline_tokens) if inline_tokens else source
            # Strict mode skips build_segment_features. Read the same emphasis
            # from the original run offsets without splitting the paragraph.
            if (raw_text == source
                    and paragraph_features.native_numbering is None
                    and 0 < paragraph_features.bold_char_ratio < 1):
                paragraph_features.inline_lead_bold = inline_lead_bold_func(
                    source, 0, len(source), paragraph_features
                )
            flat_lines.append(("text", raw_text, paragraph_features, list(inline_tokens), sect_pr))
            continue

        if not spans_from_lines:
            if sect_pr is not None or has_page_break:
                sub_features = build_unresolved_empty_segment_features(
                    paragraph_features,
                    paragraph_index=len(flat_lines),
                )
                # Structural preview intentionally has no writable token for
                # this placeholder. Retain the physical page fact separately.
                sub_features.empty_page_break = has_page_break
                flat_lines.append(("text", "", sub_features, [], sect_pr))
            continue

        following_text = ""
        for following in raw_blocks[block_index + 1:]:
            if following[0] == "paragraph":
                following_normalizer = (
                    (lambda value: value)
                    if following[2].layout_preservation_hint
                    else normalize_text_func
                )
                following_text = following_normalizer(following[1].text).strip()
                if following_text:
                    break

        span_plan = build_logical_span_plan(
            source,
            spans_from_lines,
            document_mode=document_mode,
            body_region_started=body_region_started,
            has_structural_inline=has_structural_inline,
            has_page_break=has_page_break,
            structural_preservation=structural_preservation,
            split_inline_heading_body_enabled=split_inline_heading_body_enabled,
            following_text=following_text,
            features=paragraph_features,
            source_starts_body_region_func=source_starts_body_region_func,
            split_inline_heading_body_spans_func=split_inline_heading_body_spans_func,
            validate_numbered_heading_body_split_func=(
                validate_numbered_heading_body_split_func
            ),
            should_split_structural_line_breaks_func=(
                should_split_structural_line_breaks_func
            ),
            split_structural_tail_after_numbered_heading_func=(
                split_structural_tail_after_numbered_heading_func
            ),
            validate_source_span_partition_func=validate_source_span_partition_func,
            split_standalone_addressing_spans_func=(
                split_standalone_addressing_spans_func
            ),
        )
        spans = span_plan.spans
        # Only a final physical paragraph after an established body sentence
        # may release an unseparated agency + complete date. This preserves
        # both original source offsets for subsequent SDK/Host Range binding.
        previous_text = next(
            (str(item[1]).strip() for item in reversed(flat_lines)
             if item[0] == "text" and str(item[1]).strip()),
            "",
        )
        previous_body_sentence = (
            previous_text.endswith(("。", "！", "？"))
            and not previous_text.startswith(
                ("备注：", "备注:", "注：", "说明：", "来源：", "附件：")
            )
        )
        if (
            split_terminal_signature_spans_func is not None
            and structural_preservation and not strict_preservation
            and not has_structural_inline and not following_text
            and previous_body_sentence
            and len(spans) == 1
        ):
            candidate_spans = split_terminal_signature_spans_func(source, spans)
            if candidate_spans != spans:
                validate_source_span_partition_func(source, candidate_spans)
                spans = candidate_spans
        preserve_tokens = list(inline_tokens) if span_plan.preserve_inline_tokens and len(spans) == 1 else []

        for line_index, (start, end) in enumerate(spans):
            raw_fragment = source[start:end]
            line = (
                raw_fragment
                if paragraph_features.layout_preservation_hint
                else normalize_text_func(raw_fragment)
            )
            if not line:
                continue
            sub_features = build_segment_features(
                paragraph_features,
                start,
                end,
                paragraph_index=len(flat_lines),
                is_new_line=line_index > 0,
                inline_lead_bold_func=inline_lead_bold_func,
            )
            sub_features.body_continuation_from_previous = bool(
                body_continuation_from_previous and line_index == 0
            )
            sub_features.numbering_prefix = (
                paragraph_features.numbering_prefix
                if line_index == 0
                else detect_numbering_prefix_func(line)
            )
            if line_index > 0:
                sub_features.native_numbering = None
            sub_features.segment_numbering_features = sub_features.numbering_prefix
            segment_tokens = (
                preserve_tokens
                if len(spans) == 1
                else _inline_tokens_for_source_span(
                    list(inline_tokens), source, start, end
                ) if span_plan.partition_inline_tokens and "\n" in raw_fragment
                else []
            )
            flat_lines.append((
                "text",
                line,
                sub_features,
                segment_tokens,
                sect_pr if line_index == len(spans) - 1 else None,
            ))
        body_region_started = span_plan.current_body_region

    assign_segment_ordinals(
        item[2] for item in flat_lines if item[0] == "text"
    )
    return flat_lines
