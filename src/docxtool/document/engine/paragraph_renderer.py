"""Render normal and preserved document items in their original order."""
# ruff: noqa: F821

from __future__ import annotations

import logging
from dataclasses import replace

from docxtool.document.errors import ExportError
from docxtool.document.diagnostics.logging import log_event

from .render_text import attachment_number_indent
from .render_types import rule_index_for_type, wps_format_role
from .numbering_anchor import NumberingAnchor
from .format_cleanup import clear_legacy_visual_format
from .source_language import capture_language_group
from .line_breaks import paragraph_source_layout, preserve_paragraph_source_layout
from .special_items import render_special_item
from .style_catalog import scoped_wps_date_style_id
from .inline_effects import INLINE_HEADING_BODY_MIN_CHARS
from .native_numbering_text import NativeNumberingText
from .normal import key_value_follows_body
from .paragraph_format import align_to_enum, apply_effective_style, resolve_effective_style, apply_native_style_safe
from .typography import apply_font_size, apply_run_character_spacing


def _run_style_diagnostic(paragraph, *, limit: int = 24) -> str:
    """Return run lengths and applied font properties without exposing text."""
    parts = []
    for run in list(paragraph.runs)[:limit]:
        rpr = run._element.rPr
        rfonts = rpr.rFonts if rpr is not None else None
        font = run.font
        size = font.size.pt if font.size is not None else None
        parts.append(
            ":".join(
                (
                    str(len(run.text or "")),
                    str(rfonts.get(qn("w:eastAsia"), "") if rfonts is not None else ""),
                    str(rfonts.get(qn("w:ascii"), "") if rfonts is not None else ""),
                    str(rfonts.get(qn("w:hAnsi"), "") if rfonts is not None else ""),
                    str(rfonts.get(qn("w:hint"), "") if rfonts is not None else ""),
                    "" if size is None else f"{size:g}",
                    "" if font.bold is None else str(bool(font.bold)),
                )
            )
        )
    if len(paragraph.runs) > limit:
        parts.append(f"...+{len(paragraph.runs) - limit}")
    return ";".join(parts)


def _log_heading2_inline_diagnostic(
    paragraph,
    *,
    event: str,
    paragraph_index: int,
    source_text_length: int,
    source_inline_body_start,
    rendered_inline_body_start,
    strict_preservation: bool,
    heading_rule,
    body_rule,
    run_count_before=None,
    split_applied=None,
    offset_corrected=None,
) -> None:
    full_text = paragraph.text or ""
    period_index = full_text.find("。")
    body_text_length = (
        len(full_text[rendered_inline_body_start:].strip())
        if isinstance(rendered_inline_body_start, int)
        and 0 <= rendered_inline_body_start <= len(full_text)
        else 0
    )
    log_event(
        logger,
        logging.DEBUG,
        event,
        "二级标题行内正文样式诊断",
        module="engine",
        component="paragraph_renderer",
        fields={
            "paragraph_index": paragraph_index,
            "original_text_length": source_text_length,
            "rendered_text_length": len(full_text),
            "source_inline_body_start": source_inline_body_start,
            "rendered_inline_body_start": rendered_inline_body_start,
            "period_index": period_index,
            "body_text_length": body_text_length,
            "run_count_before": run_count_before,
            "run_count_after": len(paragraph.runs),
            "run_style_signature": _run_style_diagnostic(paragraph),
            "split_applied": split_applied,
            "offset_corrected": offset_corrected,
            "strict_preservation": strict_preservation,
            "heading_font": getattr(heading_rule, "font", None),
            "body_font": getattr(body_rule, "font", None),
            "heading_size_pt": getattr(heading_rule, "font_size_pt", None),
            "body_size_pt": getattr(body_rule, "font_size_pt", None),
            "heading_bold": getattr(heading_rule, "bold", None),
            "body_bold": getattr(body_rule, "bold", None),
        },
    )


def _resolve_heading2_period_split_at(paragraph, source_inline_body_start):
    """Resolve a period-body split against the final visible paragraph text."""
    if not isinstance(source_inline_body_start, int) or source_inline_body_start <= 0:
        return None
    full_text = paragraph.text or ""
    period_index = full_text.find("。")
    if period_index < 0:
        return None
    split_at = period_index + 1
    if len(full_text[split_at:].strip()) < INLINE_HEADING_BODY_MIN_CHARS:
        return None
    return split_at


def _sync_from_core(module) -> None:
    for name, value in vars(module).items():
        if not name.startswith("__"):
            globals()[name] = value


def _attachment_title_gaps(items, source_blocks, rules):
    """The title owns its configured spacing. Never include it in the adjustments."""
    if len(rules) <= 20:
        return {}
    duplicated = rules[19].spacing_after == 1 and rules[20].spacing_before == 1
    gaps = {}
    sources = None
    for start, marker in enumerate(items):
        if marker.type_id != "attachment_page_mark" or marker.meta.get("sectPr") is not None:
            continue
        end = start + 1
        while (end < len(items) and items[end].type_id in {"body", "attachment_body"}
               and not items[end].text.strip(" \u3000")):
            end += 1
        count = end - start - 1
        if end == len(items) or items[end].type_id != "attachment_title" or not items[end].text.strip():
            continue
        if items[end].meta.get("page_break_before") or rules[20].page_break_before:
            continue
        if count and sources is None:
            sources = {row[1]: row[2]._p for row in source_blocks if row[0] == "paragraph"}
        # Empty strings are not proof of empty paragraphs: a field, anchor,
        # bookmark, forced break or section may have no visible text at all.
        for blank in items[start + 1:end]:
            source = sources.get(getattr(blank.features, "source_physical_paragraph_index", None))
            if (source is None or blank.original_text.strip(" \u3000") or blank.meta.get("page_break_before")
                    or blank.meta.get("layout_policy") == "preserve_layout"
                    or source.xpath(
                        "./*[not(self::w:pPr or self::w:r)] | ./w:r/*[not(self::w:rPr or self::w:t)]"
                        " | ./w:r/w:t[translate(., ' \u3000', '') != '']"
                        " | ./w:pPr/w:sectPr | ./w:pPr/w:numPr | ./w:pPr/w:framePr"
                    )):
                logger.debug("[附件标题间距] 标记段=%s 标题段=%s 间隔非纯空段，不合并", start, end)
                break
        else:
            # Do not overwrite explicit custom marker/title spacing, including
            # zero. Each retained blank still needs the supported minimum 1 pt.
            if duplicated:
                gaps[start] = 0
            for index in range(start + 1, end):
                gaps[index] = 1
            logger.debug(
                "[附件标题间距] 标记段=%s 标题段=%s 去除标记重复段后=%s 保留空段=%s 每空段1磅 标题段前后=%s/%s行",
                start, end, duplicated, count, rules[20].spacing_before, rules[20].spacing_after,
            )
    return gaps


def render_document_items(
    context,
    doc_data,
    rules,
    settings,
    numbered_bold_enabled=True,
    *,
    compatibility_module,
):
    """Render the existing item loop against one shared export context."""
    _compatibility_module = compatibility_module
    _sync_from_core(_compatibility_module)
    doc = context.doc
    section_relationship_parts = context.section_relationship_parts
    section_part_copier = context.section_part_copier
    stats = context.stats
    prev_was_title = context.prev_was_title
    prev_type_id = context.prev_type_id
    body_flow_started = context.body_flow_started
    line_twips = context.line_twips
    numbering_enabled = context.numbering_enabled
    native_numbering_text = NativeNumberingText(doc_data.paragraphs)
    numbering_mode = context.numbering_mode
    strict_preservation = context.strict_preservation
    normalization_processing = context.normalization_processing
    render_items = context.render_items
    paragraph_i = context.paragraph_i
    _deferred_body_log = context.deferred_body_log
    inline_heading_body_pairs = context.inline_heading_body_pairs
    section_paragraphs = context.section_paragraphs
    letterhead_enabled = context.letterhead_enabled
    style_profile = context.style_profile

    expected_item_count = len(render_items)
    rendered_item_count = 0
    special_item_count = 0
    active_heading_level = None
    superscript_rule = rules[9] if len(rules) > 9 else StyleRule.default_for_row(9)

    title_gaps = (
        _attachment_title_gaps(render_items, doc_data.source_body_blocks, rules)
        if strict_preservation and style_profile == "wps_builtin" else {}
    )
    note_number_start = None
    paragraph_sources = {row[1]: row[2] for row in doc_data.source_body_blocks if row[0] == "paragraph"}
    script_sources = {
        row[1]: row[2] for row in doc_data.source_body_blocks
        if row[0] == "paragraph" and row[2]._p.xpath(
            "./w:r/w:rPr/w:vertAlign[@w:val='superscript' or @w:val='subscript']"
        )
    }
    for i, pd in enumerate(render_items):
        if pd.type_id != "attachment_note_item":
            note_number_start = None
        if pd.type_id in {"heading1", "heading2", "heading3", "heading4"}:
            active_heading_level = int(pd.type_id[-1])
        elif pd.type_id in {
            "title",
            "title_cont",
            "attachment_page_mark",
            "attachment_title",
        }:
            active_heading_level = None

        if render_special_item(context, pd, compatibility_module=_compatibility_module):
            rendered_item_count += 1
            special_item_count += 1
            continue

        para_no = paragraph_i
        paragraph_i += 1
        try:
            # Project only confirmed whole-line evidence to the matching row;
            # never mutate the shared recognition result or its source type.
            role = wps_format_role(pd.type_id, pd.meta.get("recognition_evidence") or ())
            if role != pd.type_id:
                pd = copy.copy(pd)
                pd.type_id = role
            logger.debug("[引擎] 段落 %s: type=%s chars=%s", para_no, pd.type_id, len(pd.text))
            preserve_layout = pd.meta.get("layout_policy") == "preserve_layout"

            # 确定对应的 StyleRule 索引
            rule_index = rule_index_for_type(pd.type_id)
            raw_rule = rules[rule_index] if rule_index < len(rules) else StyleRule.default_for_row(rule_index)

            if rule_index >= len(rules):
                # Legacy short rule arrays supply defaults, not explicit values.
                raw_rule.spacing_before_explicit = raw_rule.spacing_after_explicit = False

            # meta → 重写规则（按文种分派）
            resolve_meta = None
            if not numbered_bold_enabled and pd.meta.get("numbered_bold"):
                resolve_meta = dict(pd.meta)
                resolve_meta.pop("numbered_bold", None)
            resolved = _resolve_rule(pd, raw_rule, rules, meta=resolve_meta, style_profile=style_profile)
            gap_height = title_gaps.get(i)
            if gap_height:
                resolved = copy.copy(resolved)
                resolved.line_spacing_pt = gap_height
            elif (strict_preservation and style_profile == "wps_builtin" and pd.meta.get("page_break_before")
                  and (pd.type_id == "attachment_title" or (pd.type_id == "attachment_body" and not pd.text))):
                resolved = copy.copy(resolved)
                resolved.page_break_before = True
            if pd.type_id == "attachment_page_mark":
                # Keep an explicit break on the marker. A trailing manual
                # break or a page-starting section already opens a new page.
                evidence = pd.meta.get("recognition_evidence") or ()
                if pd.meta.get("page_break_before"):
                    resolved.page_break_before = True
                elif "attachment-existing-page-boundary" in evidence or (
                    "attachment-document-start" in evidence and getattr(doc_data, "format_scope", None) is None
                ):
                    resolved.page_break_before = False
                logger.debug(
                    "[附件正文标记] 段落=%s 字体=%s 字号=%s 首行=%s 左=%s 右=%s 段前分页=%s",
                    para_no, resolved.font, resolved.font_size_pt, resolved.first_line_indent,
                    resolved.left_indent, resolved.right_indent, resolved.page_break_before,
                )
            if pd.type_id == "glossary_title":
                # A glossary still opens a separate page. Use the managed
                # title style and the ordinary run/spacing path.
                resolved.page_break_before = True

            # 空行插入（三号 16pt 行距 28 磅）。普通日期行不生成空段，
            # 也不参与标题区到正文区的一行留白。
            need_gap = (prev_was_title and is_head_gap_follow_type(pd.type_id)
                        and prev_type_id not in ("date_line", "role_name")
                        and pd.text.strip())

            if need_gap and not letterhead_enabled and not strict_preservation:
                spacer = doc.add_paragraph("")
                spPPr = spacer._element.get_or_add_pPr()
                spSpacing = OxmlElement('w:spacing')
                spSpacing.set(qn('w:line'), str(line_twips))
                spSpacing.set(qn('w:lineRule'), 'exact')
                spPPr.append(spSpacing)
                apply_font_size(spacer.add_run(""), 16)

            # Native numbers are Word numbering facts, not body text. Never
            # normalize text tokens before converting their visible marker.
            native_numbering = getattr(getattr(pd, "features", None), "native_numbering", None)
            try:
                numbering_anchor = NumberingAnchor.from_paragraph(
                    pd,
                    native_numbering_text,
                    allow_template=not strict_preservation and not pd.meta.get("colon_inline_body"),
                )
            except ValueError as exc:
                raise ExportError("NATIVE_NUMBERING_TEXT_UNSUPPORTED") from exc
            text = pd.text
            numbering_correction = bool(pd.meta.get("numbering_correction"))
            normalize_literal = bool(
                numbering_enabled and not strict_preservation and not preserve_layout
                and (normalization_processing or numbering_correction or pd.type_id.startswith("heading"))
            )
            heading_prefix = (
                str(pd.meta.get("numbering") or "")
                if normalize_literal and pd.type_id.startswith("heading")
                else ""
            )
            try:
                text = numbering_anchor.prepare_literal_text(
                    text,
                    heading_prefix=heading_prefix,
                    normalize=normalize_literal,
                    safe=numbering_mode != "off",
                )
            except ValueError as exc:
                log_event(
                    logger, logging.WARNING, "engine.numbering.literal_binding.failed",
                    "无法证明标题字面编号的原位置，未改写该编号",
                    module="engine", component="numbering",
                    fields={"stage": "numbering_anchor", "paragraph_index": para_no,
                            "operation_kind": numbering_anchor.numbering_source,
                            "original_text_length": len(pd.text)},
                    error=exc,
                )
                raise ExportError(str(exc)) from exc
            render_effects = dict(pd.meta.get("render_effects") or {})
            inline_body_start = render_effects.get("inline_body_start")
            has_inline_body = isinstance(inline_body_start, int) and inline_body_start > 0
            inline_body_remains_in_paragraph = has_inline_body
            if numbering_anchor.numbering_source == "none" and numbering_enabled and normalization_processing and not preserve_layout:
                numbering_result = normalize_numbering_text(text, safe=numbering_mode != "off")
                if numbering_result.changed:
                    text = numbering_result.text
            if numbering_anchor.numbering_source in {"none", "template_generated"} and not preserve_layout and pd.type_id.startswith("heading") and (
                normalization_processing or numbering_correction
            ):
                text = _strip_heading_numbering(text)

            inline_tokens = list(getattr(pd, "inline_tokens", None) or [])
            if normalization_processing and not preserve_layout:
                inline_tokens = _without_redundant_trailing_body_page_breaks(
                    pd,
                    render_items[i + 1] if i + 1 < len(render_items) else None,
                    inline_tokens,
                )
            if inline_tokens and text == pd.text:
                para = doc.add_paragraph("")
                _write_inline_tokens(para, inline_tokens)
            else:
                para = doc.add_paragraph(text)
            language_outputs = [para]
            source = paragraph_sources.get(getattr(pd.features, "source_physical_paragraph_index", None))
            style_id = _style_id_for_type(pd.type_id, style_profile)
            if (pd.type_id == "date_line" and style_profile == "wps_builtin" and source is not None
                    and getattr(doc_data, "format_scope", None) is not None):
                style_id = scoped_wps_date_style_id(source.part.document.styles)
            _set_paragraph_style_id(para, style_id)
            stats["format_noise_removed"] = stats.get("format_noise_removed", 0) + (
                clear_legacy_visual_format(para, preserve_layout=preserve_layout)
            )
            # Only out-of-scope source paragraphs keep auto-numbering XML.
            # Formatted paragraphs become editable text with no w:numPr.
            if native_numbering is not None:
                stats["native_numbering_converted"] += 1
            next_pd = render_items[i + 1] if i + 1 < len(render_items) else None
            if gap_height or _is_standalone_keep_heading(pd, next_pd, para.text):
                _set_keep_with_next(para)

            # Build a single effective plan before writing any paragraph
            # format; specialized inline effects continue after this step.
            default_before_lines = settings.space_before_line + (
                1 if need_gap and letterhead_enabled else 0
            )
            default_after_lines = settings.space_after_line
            if strict_preservation and need_gap and not letterhead_enabled:
                default_before_lines += 1
            if rule_index >= len(rules):
                default_before_lines, default_after_lines = raw_rule.spacing_before, raw_rule.spacing_after
            if i < 3:
                logger.debug(f"[段落{i}] XML: grid={'on' if settings.chars_per_line>0 else 'off'}")
            note_indent = None
            attachment_text_before = None
            if (style_profile == "wps_builtin" and strict_preservation and not preserve_layout
                    and native_numbering is None
                    and pd.type_id in {"attachment_note", "attachment_note_item"}
                    and resolved.alignment in {"左对齐", "left"}):
                outline = OxmlElement("w:outlineLvl")
                outline.set(qn("w:val"), "9")
                _set_unique(para._p.get_or_add_pPr(), qn("w:outlineLvl"), outline)
                # A zero entered in the editor is a real first-line setting.
                # Only the missing field selects automatic hanging placement.
                if not resolved.first_line_indent_explicit and not resolved.first_line_indent:
                    first_item = pd.type_id == "attachment_note"
                    anchor = None
                    if not first_item and note_number_start is not None and not resolved.left_indent_explicit:
                        anchor = max(resolved.left_indent, note_number_start)
                    note_indent = attachment_number_indent(
                        para.text, first_item=first_item, left=resolved.left_indent, number_start=anchor,
                        automatic=True,
                    )
                    if note_indent:
                        if first_item:
                            note_number_start = note_indent.number_start
                        attachment_text_before = note_indent.first_start
                        logger.debug(
                            "[附件说明] 段落=%s 自动悬挂 序号列=%s 首行列=%s 回行列=%s 悬挂=%s",
                            para_no, *note_indent, note_indent.wrap_start - note_indent.first_start,
                        )
                else:
                    logger.debug("[附件说明] 段落=%s 使用设置 首行=%s 左=%s 右=%s", para_no,
                                 resolved.first_line_indent, resolved.left_indent, resolved.right_indent)
            if context.provenance is not None:
                context.provenance.record(para._p, pd, attachment_text_before=attachment_text_before)
            effective = resolve_effective_style(
                resolved,
                paragraph_type=pd.type_id,
                previous_type=prev_type_id or "",
                next_type=next_pd.type_id if next_pd is not None else "",
                body_flow_started=body_flow_started,
                default_before=default_before_lines,
                default_after=default_after_lines,
                line_twips=line_twips,
                note_indent=note_indent,
                style_profile=style_profile,
            )
            if gap_height is not None:
                effective = replace(effective, spacing=replace(
                    effective.spacing,
                    before_lines=effective.spacing.before_lines if pd.type_id == "attachment_page_mark" else 0,
                    after_lines=0,
                    source="attachment_title_physical_gap",
                ))
            # A centered subtitle uses Heading2, and closing/glossary use
            # Normal for structure, not for their independently configured font.
            inherit_native_font = (
                style_profile == "wps_builtin"
                and pd.type_id not in {"title2", "closing", "glossary_item"}
                and style_id in {"Normal", "Heading1", "Heading2", "Heading3", "Heading4"}
            )
            if not apply_effective_style(
                para,
                effective,
                style_writer=apply_native_style_safe if inherit_native_font else apply_style_safe,
                paragraph_writer=_apply_rule_paragraph_format,
                fallback_indent=_apply_hanging_indent_chars,
            ):
                logger.warning(f"[引擎] 段落 {i} 样式降级，继续后续")

            source_layout = paragraph_source_layout(source) if source is not None else {}
            preserve_paragraph_source_layout(para, source_layout)

            # (colon_inline_body removed — scheme mode deleted)            # date_line 强制适应一行（自动计算压缩量）
            if getattr(resolved, 'date_line_compress', False):
                # characterSpacingControl 属于 settings，不是 pPr。日期行只使用
                # 合法的 run-level w:spacing 做局部压缩。
                text_len = len(pd.text)
                if text_len > 27:
                    shrink = min(int((text_len - 27) * 5), 40)  # 每超出1字收紧0.25pt，最多2pt
                    for run in para.runs:
                        apply_run_character_spacing(run, -shrink, mode="replace")

            # Compatibility input can still contain a heading/body sentence
            # in one ParagraphData item. Split it once into a heading and one
            # complete body paragraph; later body sentences stay together.
            if not strict_preservation and pd.type_id == "heading1" and has_inline_body:
                full_text = para.text
                rendered_inline_body_start = inline_body_start + max(
                    0, len(full_text) - len(text)
                )
                expected_body_text = full_text[rendered_inline_body_start:].strip()
                body_rule = rules[5] if len(rules) > 5 else StyleRule.default_for_row(5)
                body_para = _apply_inline_heading_body_split(
                    para, full_text, resolved, body_rule, line_twips,
                    split_at=rendered_inline_body_start,
                    remove_heading_period=True,
                    body_style_id=_style_id_for_type("body", style_profile),
                    default_spacing_before=settings.space_before_line,
                    default_spacing_after=settings.space_after_line,
                )
                if body_para is not None:
                    language_outputs.append(body_para)
                    preserve_paragraph_source_layout(body_para, source_layout)
                    inline_body_remains_in_paragraph = False
                    body_text = body_para.text
                    inline_heading_body_pairs.append((para, body_para, expected_body_text))
                    stats["body"] += 1
                    apply_superscript_split(body_para, superscript_rule, preserve_text=style_profile == "wps_builtin")
                    if numbered_bold_enabled:
                        _apply_special_bold(body_para, body_text)
                    _deferred_body_log.append(
                        f"[排版] #{i}h1→body | chars={len(body_text)} | "
                        f"字体={body_rule.font} | 字号={body_rule.font_size_pt}pt | 加粗={body_rule.bold} | "
                        f"对齐={body_rule.alignment} | 首行缩进={body_rule.first_line_indent}字符 | "
                        f"行距={body_rule.line_spacing_pt if body_rule.line_spacing_pt is not None else settings.line_spacing_value}pt固定 | "
                        f"对网={0 if body_rule.line_spacing_pt is not None else 1}"
                    )

            # X是/固定词组 特殊加粗
            inline_heading2_colon = bool(
                pd.type_id == "heading2"
                and (
                    pd.meta.get("numbered_heading2_colon_inline_body")
                    or getattr(
                        getattr(pd, "features", None),
                        "numbered_heading2_colon_inline_body",
                        False,
                    )
                )
            )
            inline_heading2_period = bool(
                pd.type_id == "heading2"
                and (
                    pd.meta.get("numbered_heading2_period_inline_body")
                    or getattr(
                        getattr(pd, "features", None),
                        "numbered_heading2_period_inline_body",
                        False,
                    )
                )
            )
            inline_heading2_body = inline_heading2_colon or inline_heading2_period
            if (
                not preserve_layout
                and not inline_heading2_body
                and numbered_bold_enabled
                and pd.meta.get("numbered_bold")
                and not pd.meta.get("inline_lead_bold")
                and para.runs
            ):
                _apply_special_bold(para, pd.text)

            follow_body = key_value_follows_body(pd, resolved, style_profile)
            # A colon in another role (e.g. a glossary label) must not trigger
            # the legacy A:B writer and overwrite that row's spacing and size.
            apply_field_effects = (
                not preserve_layout and not follow_body
                and pd.type_id in {"body", "key_value_line", "responsibility_line"}
            )
            if apply_field_effects and pd.type_id == "responsibility_line" and para.runs:
                _apply_responsibility_line(
                    para,
                    pd.text,
                    list(render_effects.get("responsibility_lines") or []),
                )

            # 冒号关键词加粗（如"责任单位：区政府" → "责任单位："加粗）
            if (
                apply_field_effects
                and not inline_heading2_body
                and pd.type_id != "responsibility_line"
                and pd.meta.get("colon_bold")
                and para.runs
            ):
                _apply_colon_bold(
                    para,
                    pd.text,
                    render_effects.get("colon_bold_range"),
                )

            legacy_field_layout = (
                apply_field_effects
                and not inline_heading2_body
                and (pd.type_id == "responsibility_line" or pd.meta.get("colon_bold"))
                and para.runs
            )
            if legacy_field_layout:
                _apply_key_value_line_format(para)


            # Source-backed inline emphasis keeps one physical body paragraph.
            if (
                not preserve_layout
                and not inline_heading2_body
                and pd.meta.get("inline_lead_bold")
                and para.runs
            ):
                # Unnumbered lead fragments inherit the next heading level's
                # character format. Public-document lead levels stop at three.
                lead_level = min((active_heading_level or 0) + 1, 3)
                lead_rule_index = rule_index_for_type(f"heading{lead_level}")
                lead_rule = (
                    rules[lead_rule_index]
                    if lead_rule_index < len(rules)
                    else StyleRule.default_for_row(lead_rule_index)
                )
                # Body lead emphasis changes weight only.  Its character
                # format remains the body rule; heading typography is used
                # only for genuine heading/lead nodes.
                if pd.type_id == "body":
                    effective_lead_rule = rules[5] if len(rules) > 5 else resolved
                else:
                    effective_lead_rule = lead_rule
                _apply_inline_lead_bold(
                    para, pd.text, resolved, effective_lead_rule,
                    numbered=numbered_bold_enabled and bool(pd.meta.get("numbered_bold")),
                )

            # The anchor owns numbering provenance and commits one visible
            # prefix only. The source-native number was resolved before cleanup.
            try:
                prefix_added = numbering_anchor.write_once(para, resolved)
            except ValueError as exc:
                raise ExportError(str(exc)) from exc
            if prefix_added:
                stats["numbering_prefixes_inserted"] = (
                    stats.get("numbering_prefixes_inserted", 0) + 1
                )
            logger.debug(
                "[编号] source=%s heading_level=%s written=%s",
                numbering_anchor.numbering_source,
                numbering_anchor.heading_level,
                numbering_anchor.numbering_written,
            )

            if (strict_preservation and not preserve_layout and pd.type_id == "heading1"
                    and has_inline_body):
                # Web can create a second paragraph. The native writer keeps
                # the original period and styles only the following text as body.
                _apply_numbered_heading2_period_format(
                    para, _resolve_heading2_period_split_at(para, inline_body_start),
                    resolved, rules[5] if len(rules) > 5 else StyleRule.default_for_row(5),
                    numbered_bold_enabled=numbered_bold_enabled,
                )

            if pd.type_id == "heading2":
                body_rule = rules[5] if len(rules) > 5 else StyleRule.default_for_row(5)
                legacy_rendered_inline_body_start = (
                    inline_body_start + max(0, len(para.text) - len(text))
                    if has_inline_body
                    else None
                )
                period_rendered_inline_body_start = (
                    _resolve_heading2_period_split_at(para, inline_body_start)
                    if has_inline_body
                    else None
                )
                rendered_inline_body_start = (
                    legacy_rendered_inline_body_start
                    if inline_heading2_colon
                    else period_rendered_inline_body_start
                )
                offset_corrected = (
                    not inline_heading2_colon
                    and period_rendered_inline_body_start is not None
                )
                run_count_before = len(para.runs)
                _log_heading2_inline_diagnostic(
                    para,
                    event="render.heading2.inline_body.plan",
                    paragraph_index=i,
                    source_text_length=len(pd.text),
                    source_inline_body_start=inline_body_start,
                    rendered_inline_body_start=rendered_inline_body_start,
                    strict_preservation=strict_preservation,
                    heading_rule=resolved,
                    body_rule=body_rule,
                    run_count_before=run_count_before,
                    offset_corrected=offset_corrected,
                )
                if not strict_preservation and inline_heading2_colon:
                    _apply_numbered_heading2_colon_format(
                        para, rendered_inline_body_start, resolved, body_rule,
                        numbered_bold_enabled=numbered_bold_enabled,
                    )
                elif not strict_preservation and inline_heading2_period:
                    _apply_numbered_heading2_period_format(
                        para, rendered_inline_body_start, resolved, body_rule,
                        numbered_bold_enabled=numbered_bold_enabled,
                    )
                elif not strict_preservation:
                    _apply_numbered_heading2_period_format(
                        para, rendered_inline_body_start, resolved, body_rule,
                        numbered_bold_enabled=numbered_bold_enabled,
                    )
                else:
                    # WPS 正式排版使用 strict_preservation=True，但同一物理
                    # 段落中的句号后文本仍必须切换到正文规则。这里只调整
                    # 行内 run 样式，不改变源文字、段落边界或物理顺序。
                    if rendered_inline_body_start is not None:
                        _apply_numbered_heading2_period_format(
                            para, rendered_inline_body_start, resolved, body_rule,
                            numbered_bold_enabled=numbered_bold_enabled,
                        )
                    else:
                        _enforce_inline_heading2_format(para, resolved.bold, body_rule.bold)
                _log_heading2_inline_diagnostic(
                    para,
                    event="render.heading2.inline_body.result",
                    paragraph_index=i,
                    source_text_length=len(pd.text),
                    source_inline_body_start=inline_body_start,
                    rendered_inline_body_start=rendered_inline_body_start,
                    strict_preservation=strict_preservation,
                    heading_rule=resolved,
                    body_rule=body_rule,
                    run_count_before=run_count_before,
                    split_applied=(len(para.runs) != run_count_before),
                    offset_corrected=offset_corrected,
                )

            # 名词解释条目按同一设置行分别写入关键词和内容。
            if not preserve_layout and pd.meta.get("glossary_item") and para.runs:
                _apply_glossary_item(para, pd.text, resolved, style_profile=style_profile)

            source_script = script_sources.get(getattr(pd.features, "source_physical_paragraph_index", None))
            if source_script is not None:
                context.source_scripts[para._p] = (source_script, pd.features)

            # 上标拆分
            if not preserve_layout:
                apply_superscript_split(para, superscript_rule, preserve_text=style_profile == "wps_builtin")

            # 最终强制 snapToGrid
            pPr_final = para._element.get_or_add_pPr()
            if (style_profile == "wps_builtin" and pd.type_id == "title2"
                    and len(rules) > 2 and rules[2].page_break_before and not resolved.page_break_before):
                # The centered subtitle shares Heading2 but has its own row.
                para.paragraph_format.page_break_before = False
            heading_type = pd.type_id in ('title', 'heading1', 'heading2', 'heading3', 'heading4')
            inline_body_uses_same_paragraph = (
                pd.type_id.startswith('heading')
                and (inline_body_remains_in_paragraph or inline_heading2_body)
            )
            if not preserve_layout and inline_body_uses_same_paragraph:
                # Font/weight stay split by run; alignment belongs to the body
                # sharing this physical paragraph, not the standalone heading.
                body_rule = rules[5] if len(rules) > 5 else StyleRule.default_for_row(5)
                body_alignment = align_to_enum(body_rule.alignment)
                if body_alignment is not None:
                    para.alignment = body_alignment
                context.mixed_body_paragraph_elements.add(para._p)
            elif not preserve_layout and pd.meta.get("inline_lead_bold"):
                context.mixed_body_paragraph_elements.add(para._p)
            independent_line = resolved.line_spacing_pt is not None and not (
                style_profile == "wps_builtin" and pd.type_id == "attachment_title"
                and resolved.line_spacing_pt == settings.line_spacing_value
            )
            snap_val = '0' if (independent_line or (heading_type and not inline_body_uses_same_paragraph)) else '1'
            snap = OxmlElement('w:snapToGrid')
            snap.set(qn('w:val'), snap_val)
            _set_unique(pPr_final, qn('w:snapToGrid'), snap)
            if pd.meta.get("sectPr") is not None:
                section_paragraphs.append((para, pd.meta.get("sectPr")))
                _copy_paragraph_sectPr(
                    para,
                    pd.meta.get("sectPr"),
                    section_relationship_parts,
                    section_part_copier,
                    settings,
                    doc_data.doc_mode,
                )
            # 段落排版日志（每段汇总格式信息）
            text_digest = hashlib.sha256(pd.text.encode("utf-8")).hexdigest()[:12]
            indent = (note_indent.first_start - note_indent.wrap_start if note_indent
                      else getattr(resolved, 'first_line_indent', 0))
            log_event(
                logger, logging.DEBUG, "render.paragraph.profile",
                f"[排版] #{i} {pd.type_id} | "
                f"chars={len(pd.text)} text_sha256={text_digest} | "
                f"字体={resolved.font} | "
                f"字号={resolved.font_size_pt}pt | "
                f"加粗={resolved.bold} | "
                f"对齐={para.alignment} | "
                f"首行缩进={indent:g}字符 | "
                f"规则索引={rule_index} 段前后={effective.spacing.before_lines:g}/{effective.spacing.after_lines:g}行 "
                f"间距来源={effective.spacing.source} 字体来源={'native_style' if inherit_native_font else 'rule'} | "
                f"行距={resolved.line_spacing_pt if resolved.line_spacing_pt is not None else settings.line_spacing_value}pt固定 | "
                f"对网={snap_val}" + (" | 键值行=跟随正文" if follow_body else "")
                + (" | 原稿首句加粗=已识别" if pd.meta.get("inline_lead_bold") else "")
                + (" | 键值行=独立格式覆盖" if legacy_field_layout else "")
                + (f" | 日期样式={style_id}" if pd.type_id in {"date_line", "sign_date"} else "")
                + (f" | 关键词字体={resolved.glossary_label_font}" if pd.type_id == "glossary_item" else ""),
                module="engine", component="paragraph_renderer",
                fields={"paragraph_index": i, "stage": "render", "strict_preservation": strict_preservation},
            )
            # 输出 heading1 拆出的 body 日志
            for log_line in _deferred_body_log:
                logger.debug(log_line)
            _deferred_body_log.clear()

            # 记录头部区域；后接正文或一级标题时需要空一行。
            prev_was_title = is_head_type_requiring_gap(pd.type_id)
            prev_type_id = pd.type_id
            if is_body_flow_type(pd.type_id):
                body_flow_started = True

            # 统计
            if pd.type_id in stats:
                stats[pd.type_id] += 1
            elif pd.type_id.startswith("heading"):
                k = pd.type_id
                stats[k] = stats.get(k, 0) + 1
            else:
                stats["body"] += 1
            if style_profile != "wps_builtin":
                language_group = capture_language_group(
                    language_outputs, paragraph_sources,
                    pd.meta.get("render_source_language_features", (pd.features,)),
                    prefix=numbering_anchor.prefix if prefix_added else "",
                    literal_numbering=numbering_anchor.numbering_source == "source_literal" and normalize_literal,
                    sign_date=pd.type_id in {"sign_date", "date_line"},
                )
                if language_group is not None:
                    context.source_language_groups.append(language_group)
            rendered_item_count += 1

        except ExportError:
            raise
        except Exception as e:
            raise ExportError(
                f"RENDER_PARAGRAPH_FAILED:type={pd.type_id}:index={i}"
            ) from e

    if rendered_item_count != expected_item_count:
        raise ExportError(
            "RENDER_OBJECT_CONSERVATION_FAILED:"
            f"expected={expected_item_count}:rendered={rendered_item_count}:"
            f"special={special_item_count}"
        )
