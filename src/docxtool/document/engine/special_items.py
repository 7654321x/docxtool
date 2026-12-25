"""Render preserved non-text items in their original input order."""

from __future__ import annotations

from docx.oxml.ns import qn

from docxtool.document.effective_format import ParagraphFormatContext


def _preserve_caption_latin_defaults(source, copied):
    """A remapped style cannot inherit from the old document's docDefaults."""
    context = ParagraphFormatContext(source)
    for run, target in zip(source.runs, copied.findall(qn("w:r"))):
        if not any(c.isascii() and not c.isspace() for c in run.text):
            continue
        for slot in ("ascii", "hAnsi"):
            value, origin = context.font_slot(run, slot)
            if value and origin == "doc_defaults":
                target.get_or_add_rPr().get_or_add_rFonts().set(qn("w:" + slot), value)


def render_special_item(context, paragraph_data, *, compatibility_module) -> bool:
    doc = context.doc
    relationship_part_copier = context.relationship_part_copier
    referenced_style_copier = context.referenced_style_copier
    protected_paragraph_elements = context.protected_paragraph_elements

    def record_protected(element, source):
        protected_paragraph_elements.add(element)
        if getattr(context, "provenance", None) is not None:
            context.provenance.record(element, paragraph_data, source)
    if paragraph_data.type_id == "__table__":
        try:
            compatibility_module._copy_table(
                doc,
                paragraph_data.meta.get("table"),
                relationship_part_copier,
                referenced_style_copier,
            )
        except Exception as exc:
            raise compatibility_module.ExportError(
                f"表格完整复制失败，已中止导出: {exc}"
            ) from exc
        return True
    if paragraph_data.type_id == "__image__":
        try:
            record_protected(
                compatibility_module._copy_image(
                    doc,
                    paragraph_data.meta.get("image_xml"),
                    relationship_part_copier,
                ), paragraph_data.meta.get("image_xml"),
            )
        except Exception as exc:
            raise compatibility_module.ExportError(
                f"图片完整复制失败，已中止导出: {exc}"
            ) from exc
        return True
    if paragraph_data.type_id == "__object_caption__":
        try:
            # In-place WPS never owns a protected caption's spacing. Preserve
            # both its explicit formatting and the original default style in
            # the scratch reference instead of asking Writer for zero spacing.
            native_reference = (context.strict_preservation and context.provenance is not None
                                and context.style_profile == "wps_builtin")
            source_caption = paragraph_data.meta.get("paragraph_xml")
            # Web replaces Normal for the official grid. Keep a caption's
            # source font cascade when a referenced style actually supplies it.
            needs_style = (native_reference or source_caption._p.xpath("./w:pPr/w:pStyle | ./w:r/w:rPr/w:rStyle")
                           or (source_caption.style is not None and source_caption.style.element.rPr is not None))
            caption_element = compatibility_module._copy_preserved_paragraph(
                doc,
                source_caption,
                relationship_part_copier,
                referenced_style_copier if needs_style else None,
            )
            if not native_reference:
                if needs_style:
                    _preserve_caption_latin_defaults(source_caption, caption_element)
                compatibility_module._set_object_caption_zero_spacing(caption_element)
            record_protected(caption_element, paragraph_data.meta.get("paragraph_xml"))
        except Exception as exc:
            raise compatibility_module.ExportError(
                f"题注完整复制失败，已中止导出: {exc}"
            ) from exc
        return True
    if paragraph_data.type_id == "__letterhead__":
        if context.preserve_input_letterhead:
            try:
                record_protected(
                    compatibility_module._copy_preserved_paragraph(
                        doc,
                        paragraph_data.meta.get("paragraph_xml"),
                        relationship_part_copier,
                        referenced_style_copier,
                    ), paragraph_data.meta.get("paragraph_xml"),
                )
            except Exception as exc:
                raise compatibility_module.ExportError(
                    f"已有版头完整复制失败，已中止导出: {exc}"
                ) from exc
        return True
    if paragraph_data.type_id == "__preserved_block__":
        from .preservation import copy_semantic_block

        copy_semantic_block(
            doc, paragraph_data.meta["source_element"], paragraph_data.meta["source_part"],
            relationship_part_copier, referenced_style_copier,
        )
        context.stats["semantic_blocks_preserved"] = context.stats.get("semantic_blocks_preserved", 0) + 1
        return True
    if paragraph_data.type_id == "__preserved_source__":
        try:
            element = compatibility_module._copy_preserved_paragraph(
                doc,
                paragraph_data.meta.get("paragraph_xml"),
                relationship_part_copier,
                referenced_style_copier,
            )
            native_numbering = paragraph_data.meta.get("native_numbering")
            if native_numbering is not None:
                from docx.text.paragraph import Paragraph

                context.native_numbering_copier.apply(
                    Paragraph(element, doc._body), native_numbering
                )
                context.native_numbering_elements.add(element)
            record_protected(element, paragraph_data.meta.get("paragraph_xml"))
        except Exception as exc:
            raise compatibility_module.ExportError(
                f"受保护段落完整复制失败，已中止导出: {exc}"
            ) from exc
        return True
    return False
