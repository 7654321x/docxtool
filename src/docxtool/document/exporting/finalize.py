"""Finalize page structures, validation, statistics, and DOCX saving."""
# ruff: noqa: F821

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from docxtool.ooxml_package import preserve_source_note_parts
from docxtool.document.engine.letterhead import LetterheadResult
from docxtool.document.engine.inline_effects import restore_source_scripts
from docxtool.document.engine.source_language import restore_language_groups
from docxtool.document.engine.sections import fit_mixed_body_paragraphs_to_grid
from docxtool.document.engine.table import format_tables
from docxtool.document.engine.line_breaks import apply_chinese_line_break_rules


def _sync_from_core(module) -> None:
    for name, value in vars(module).items():
        if not name.startswith("__"):
            globals()[name] = value


def finalize_export(
    context,
    doc_data,
    rules,
    settings,
    output_path,
    page_number_enabled,
    page_number_options,
    signature_block_options,
    table_format_options,
    cleanup_options,
    letterhead_options,
    *,
    compatibility_module,
    chinese_line_break_options=None,
):
    _sync_from_core(compatibility_module)
    doc = context.doc
    protected_paragraph_elements = context.protected_paragraph_elements
    letterhead_detection = context.letterhead_detection
    letterhead_enabled = context.letterhead_enabled
    stats = context.stats
    section_paragraphs = context.section_paragraphs
    section_relationship_parts = context.section_relationship_parts
    section_part_copier = context.section_part_copier
    page_rule = context.page_rule
    inline_heading_body_pairs = context.inline_heading_body_pairs
    local_scope = getattr(doc_data, "format_scope", None) is not None
    preserve_native_sections = not local_scope and bool(getattr(settings, "preserve_section_layout", False))
    preserve_section_layout = local_scope or preserve_native_sections
    if preserve_native_sections:
        stats["native_sections_preserved"] = True
    digit_rule = rules[6] if len(rules) > 6 else None
    letter_rule = rules[7] if len(rules) > 7 else None
    superscript_rule = rules[9] if len(rules) > 9 else None

    # 标题正文拆分首先按原始正文做一次完整性校验；随后预测允许的
    # 上标规范化文本，避免导出末尾把确定性的 "[n]" 改写误判为内容损坏。
    finalized_inline_heading_body_pairs = []
    for heading_para, body_para, expected_body_text in inline_heading_body_pairs:
        _verify_inline_heading_body_pair(
            heading_para,
            body_para,
            expected_body_text,
            expected_body_style_id=_style_id_for_type(
                "body",
                context.style_profile,
            ),
        )
        finalized_inline_heading_body_pairs.append(
            (
                heading_para,
                body_para,
                _predict_universal_superscript_text(body_para),
            )
        )

    # 后处理：上标统一
    for para in doc.paragraphs:
        if para._p in protected_paragraph_elements:
            continue
        _apply_universal_superscript(para, superscript_rule)

    # 版头只负责首页正文流，不得覆盖整篇文档的页面设置。
    page_settings = settings
    if not preserve_section_layout:
        apply_page_settings(
            doc,
            page_settings,
            doc_data.doc_mode,
            style_profile=context.style_profile,
        )
    _preserve_even_and_odd_headers_setting(doc, doc_data)

    # Structural-preservation mode may split a previously fused leading
    # paragraph into a document number, title and role line.  The source-level
    # detector cannot see that virtual structure, so inspect the rebuilt body
    # once before deciding whether to preserve or complete an existing header.
    apply_detection = letterhead_detection
    if letterhead_detection.status == "none":
        rebuilt_detection = detect_letterhead(doc)
        if rebuilt_detection.status != "none":
            apply_detection = rebuilt_detection
    if letterhead_enabled and letterhead_detection.status != "none":
        # Existing source blocks were intentionally omitted above. Keep the
        # original status for reporting without applying source indexes to the
        # rebuilt output body.
        apply_detection = LetterheadDetection(
            letterhead_detection.status,
            (),
            letterhead_detection.details,
            letterhead_detection.fields,
        )
    letterhead_result = (
        LetterheadResult("preserved", apply_detection.status)
        if local_scope
        else apply_letterhead(
            doc,
            letterhead_options,
            detection=apply_detection,
            rules=rules,
            settings=page_settings,
        )
    )
    # Newly rendered letterhead text is eligible for the final font layer,
    # but remains protected from general cleanup and paragraph invariants.
    new_letterhead_paragraphs = {
        element for element in letterhead_result.protected_elements if element.tag == qn("w:p")
    }
    protected_paragraph_elements.update(letterhead_result.protected_elements)
    stats["letterhead_detection"] = letterhead_result.detection
    stats["letterhead_action"] = letterhead_result.action
    stats["compatibility_warnings"] = list(letterhead_result.warnings)

    for para, sectPr in section_paragraphs:
        _copy_paragraph_sectPr(
            para,
            sectPr,
            section_relationship_parts,
            section_part_copier,
            None if preserve_section_layout else page_settings,
            doc_data.doc_mode,
        )

    _replace_body_sectPr(
        doc,
        getattr(doc_data, "body_sectPr", None),
        section_relationship_parts,
        section_part_copier,
        None if preserve_section_layout else page_settings,
        doc_data.doc_mode,
    )

    stats["signature_blocks_adjusted"] = (
        0 if local_scope else apply_signature_block(
            doc, signature_block_options, profile_rules=rules if len(rules) > 23 else None,
        )
    )

    if preserve_section_layout:
        pass
    elif page_number_options is not None:
        if _feature_enabled(page_number_options, True):
            page_options = dict(_feature_options(page_number_options))
            page_options["_layout_owns_footer_distance"] = True
            page_options.setdefault("font_name", page_rule.font)
            page_options.setdefault("font_size_pt", page_rule.font_size_pt)
            page_options.setdefault("bold", page_rule.bold)
            if isinstance(page_options.get("first_page"), bool):
                page_options["first_page"] = "show" if page_options["first_page"] else "hide"
            apply_page_number(doc, page_options)
    elif page_number_enabled:
        apply_page_number(
            doc,
            {
                "style": "dash",
                "position": "outside",
                "first_page": True,
                "font_name": page_rule.font,
                "font_size_pt": page_rule.font_size_pt,
                "bold": page_rule.bold,
                "offset_from_text_mm": 7,
                "_layout_owns_footer_distance": True,
            },
        )

    # Optional, formatting-only table pass; never reflow or insert paragraphs.
    if not local_scope and isinstance(table_format_options, dict) and table_format_options.get("enabled") is True:
        table_options = dict(table_format_options)
        header = {}
        if table_options.pop("header_repeat", False):
            header["repeat"] = True
        if table_options.pop("header_bold", False):
            header["bold"] = True
        if header:
            # The low-level header API defaults to repeating. Preserve the profile’s explicit opt-out.
            header.setdefault("repeat", False)
            table_options["header"] = header
        if table_options.get("cell_margin_cm") is None:
            table_options.pop("cell_margin_cm", None)
        if table_options.get("width_pct") is None:
            table_options.pop("width_pct", None)
        format_tables(doc, table_options)
    if not local_scope and _feature_enabled(cleanup_options, False):
        cleanup_styles(doc, _feature_options(cleanup_options), protected_paragraph_elements)

    # 页面行数诊断
    page_h_cm = (
        page_settings.page_height_cm - page_settings.margin_top_cm - page_settings.margin_bottom_cm
    )
    max_lines = page_h_cm / (page_settings.line_spacing_value * 0.0353)  # pt→cm
    logger.debug(
        f"[页面] 版心高度={page_h_cm:.1f}cm 行距={page_settings.line_spacing_value}pt → 理论最大={max_lines:.1f}行 设定={page_settings.lines_per_page}行"
    )

    invariant_stats = _enforce_body_paragraph_invariants(
        doc,
        protected_paragraph_elements | context.native_numbering_elements,
        style_profile=context.style_profile,
    )
    stats.update(invariant_stats)
    stats["style_fallback_count"] = stats["fallback_count"]
    if invariant_stats["fallback_count"] or invariant_stats["numpr_removed"]:
        logger.info(
            "[结构样式] fallback_count=%s numpr_removed=%s",
            invariant_stats["fallback_count"],
            invariant_stats["numpr_removed"],
        )

    preflight_actions = getattr(doc_data, "preflight_actions", ())
    for action, reason in (
        ("unsafe-external-hyperlink", "unsafe_external_hyperlink"),
        ("external-template-detached", "external_attached_template"),
    ):
        if action in preflight_actions:
            # Earlier no-follow cleanup is part of the same export's audit.
            # Neither hyperlink text nor source typography was removed.
            stats.setdefault("removed_external_relationships", []).append(
                {"source": "preflight", "reason": reason}
            )

    # Note references in preserved OOXML require their source OPC parts.
    # Copy the actual parts and nested relationships, without generating
    # replacement note IDs or changing any user footnote text.
    source_document = getattr(doc_data, "source_document", None)
    original_path = getattr(doc_data, "filepath", "")
    native_reference = context.style_profile == "wps_builtin" and context.provenance is not None
    if (preserve_native_sections or native_reference) and source_document is not None:
        source_settings = source_document.part._settings_part
        target_settings = doc.part._settings_part
        # A scratch reference for native writing is not a newly authored DOCX:
        # do not synthesize compatibility, tab stops, document protection or
        # other settings which Writer has no operation to apply. OPC-local
        # relationships must still go through the existing strict plan check.
        if not source_settings.rels and not target_settings.rels:
            reference = deepcopy(source_settings._element)
            if not preserve_section_layout:
                # Page numbering may own the explicit odd/even footer switch.
                # Do not copy UpdateFields or other export-only defaults.
                even_odd = target_settings._element.find(qn("w:evenAndOddHeaders"))
                if even_odd is not None:
                    reference.replace(reference.get_or_add_evenAndOddHeaders(), deepcopy(even_odd))
            target_settings._element = reference
    if source_document is not None:
        if not native_reference:
            from docxtool.document.engine.source_default_language import preserve_source_language_defaults, unconfirmed_nondefault_style_bindings
            stats["source_language_defaults"] = preserve_source_language_defaults(
                source_document, doc, settings.east_asia_language, local_scope=local_scope)
            unconfirmed = unconfirmed_nondefault_style_bindings(source_document)
            if unconfirmed:
                stats["source_language_defaults"]["status"] = "UNCONFIRMED_ROLE_LANGUAGE"
                stats["source_language_defaults"]["unconfirmed_style_rows"] = list(unconfirmed)
                logger.warning("[格式核验] %s 个非默认样式语言绑定未能确认，未将其写入全局样式", len(unconfirmed))
        preserve_source_note_parts(source_document, doc)
    elif original_path and Path(original_path).is_file():
        # Compatibility path for synthetic/legacy DocumentData objects only.
        preserve_source_note_parts(original_path, doc)

    # Last-pass paragraph property adjustment. Enabled explicitly and isolated
    # from textual punctuation replacement, cleanup and body invariants.
    if not local_scope:
        stats["chinese_line_break_paragraphs"] = apply_chinese_line_break_rules(
            doc, chinese_line_break_options
        )
    elif context.style_profile == "wps_builtin" and context.provenance is not None:
        # Source indexes are bound before layout. Never infer membership
        # from reflowed page numbers, text equality or final row position.
        selected = doc_data.format_scope.source_physical_paragraph_indexes
        owned = (
            para for para in doc.paragraphs
            if (origin := context.provenance.by_output.get(para._p))
            and not origin["preserved"] and origin["source_index"] in selected
            and origin["start_utf16"] == 0 and origin["end_utf16"] == origin["source_length_utf16"]
        )
        stats["chinese_line_break_paragraphs"] = apply_chinese_line_break_rules(
            doc, chinese_line_break_options, selected_body=owned
        )

    # Font priority is final for owned body and newly rendered letterhead text.
    # Existing protected content, page-number fields and table stories stay outside it.
    adjusted_paragraphs = 0
    for para in doc.paragraphs:
        if para._p in protected_paragraph_elements and para._p not in new_letterhead_paragraphs:
            continue
        if para._p in context.source_scripts:
            count = restore_source_scripts(para, *context.source_scripts.pop(para._p))
            logger.debug("[正文保真] 已按原文位置恢复上下标 范围数=%s", count)
        _apply_digit_latin_font(para, digit_rule, letter_rule, inherit_symbols=native_reference,
                                isolate_break_text=True)
        adjusted_paragraphs += 1
    if context.source_scripts:
        raise ExportError("上下标所在段落已移动，无法可靠定位；已停止导出")
    logger.debug(
        "[全局西文字体] 结构与样式收尾后处理 段落数=%s 数字=%s 字母=%s",
        adjusted_paragraphs, getattr(digit_rule, "font", None) or "默认",
        getattr(letter_rule, "font", None) or "默认",
    )

    if (native_reference and preserve_native_sections and getattr(settings, "format_story_distances", False)
            and len(doc.sections) > 1):
        from docxtool.document.engine.sections import set_story_distances
        # Do not synthesize w:pgMar or invent an original binding. Unsupported
        # legacy sections retain their geometry under the existing preservation policy.
        margins = [sect._sectPr.findall(qn("w:pgMar")) for sect in doc.sections]
        if all(len(nodes) == 1 and all((nodes[0].get(qn("w:" + k)) or "").isdigit()
                                      for k in ("header", "footer")) for nodes in margins):
            for nodes in margins:
                set_story_distances(nodes[0], settings)
            stats["native_preserved_story_distances"] = True
    # Only whole-document official exports own the grid baseline. Local scope
    # preserves the source section/style geometry and must not reinterpret it.
    if not preserve_section_layout or (native_reference and preserve_native_sections):
        fit_mixed_body_paragraphs_to_grid(
            doc,
            context.mixed_body_paragraph_elements - protected_paragraph_elements,
            settings=page_settings,
            retained=preserve_native_sections,
        )

    for heading_para, body_para, expected_body_text in finalized_inline_heading_body_pairs:
        _verify_inline_heading_body_pair(
            heading_para,
            body_para,
            expected_body_text,
            expected_body_style_id=_style_id_for_type(
                "body",
                context.style_profile,
            ),
        )
    stats["inline_heading_body_verified"] = len(finalized_inline_heading_body_pairs)
    if context.source_language_groups:
        stats["source_language"] = restore_language_groups(doc, context.source_language_groups)


    # 保存
    try:
        doc.save(output_path)
    except Exception as e:
        raise ExportError(f"保存失败 {output_path}: {e}")

    return stats
