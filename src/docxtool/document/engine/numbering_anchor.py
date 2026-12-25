"""One numbering owner per rendered Official paragraph.

The anchor is an internal snapshot of recognition output, not an OOXML bookmark.
Keep the source numbering evidence until a visible prefix has been committed once.
"""
from __future__ import annotations

from dataclasses import dataclass

from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from .numbering import detect_numbering_token, normalize_numbering_text
from .render_text import strip_heading_numbering


@dataclass
class NumberingAnchor:
    heading_level: int | None
    numbering_source: str
    prefix: str
    numbering_written: bool = False

    @classmethod
    def from_paragraph(cls, paragraph_data, source_numbers, *, allow_template: bool):
        """Freeze the recognized type and number source before format cleanup."""
        kind = str(getattr(paragraph_data, "type_id", "") or "")
        heading_level = int(kind[-1]) if kind in {
            "heading1", "heading2", "heading3", "heading4"
        } else None
        features = getattr(paragraph_data, "features", None)
        native = getattr(features, "native_numbering", None)
        text = str(getattr(paragraph_data, "text", "") or "")
        if native is not None:
            return cls(heading_level, "source_native", source_numbers.prefix(native))

        literal = detect_numbering_token(text)
        if literal is not None:
            return cls(heading_level, "source_literal", literal.raw)

        meta = getattr(paragraph_data, "meta", None) or {}
        prefix = str(meta.get("numbering") or "") if allow_template else ""
        return cls(
            heading_level,
            "template_generated" if prefix else "none",
            prefix,
        )

    def prepare_literal_text(
        self, text: str, *, heading_prefix: str = "", normalize: bool = False,
        safe: bool = True,
    ) -> str:
        """Normalize typed markers only when the caller enabled that policy.

        Native source numbering is never recalculated. For typed heading
        markers the recognized heading's canonical meta owns the replacement;
        for body lists the existing conservative token normalizer owns it.
        The anchor still records a single source-literal numbering owner.
        """
        if self.numbering_source != "source_literal" or not normalize:
            return text
        if heading_prefix and self.heading_level is not None:
            body = strip_heading_numbering(text)
            if not body or body == text:
                token = detect_numbering_token(text)
                if token is not None and token.raw == self.prefix and not token.body.strip():
                    # A real standalone source marker has nothing to renumber.
                    # Keep its exact text for write_once instead of synthesizing
                    # a second number or requiring a following paragraph.
                    return text
                raise ValueError("NUMBERING_ANCHOR_LITERAL_MISSING")
            self.prefix = heading_prefix
            return heading_prefix + body
        result = normalize_numbering_text(text, safe=safe)
        if result.changed:
            token = detect_numbering_token(result.text)
            if token is None:
                raise ValueError("NUMBERING_ANCHOR_LITERAL_MISSING")
            self.prefix = token.raw
        return result.text

    def write_once(self, paragraph, rule) -> bool:
        """Write the single visible number, or confirm a source literal is present.

        Return True only for a newly inserted run; never mutate native numPr.
        """
        if self.numbering_written:
            raise ValueError("NUMBERING_ANCHOR_ALREADY_WRITTEN")
        # This output paragraph must not carry a second automatic numbering layer.
        ppr = paragraph._element.pPr
        if ppr is not None and ppr.find(qn("w:numPr")) is not None:
            raise ValueError("NUMBERING_ANCHOR_NATIVE_XML_PRESENT")
        if not self.prefix:
            self.numbering_written = True
            return False

        visible = paragraph.text or ""
        if visible.lstrip().startswith(self.prefix):
            self.numbering_written = True
            return False
        if self.numbering_source == "source_literal":
            raise ValueError("NUMBERING_ANCHOR_LITERAL_MISSING")
        if self.numbering_source == "source_native":
            # A typed prefix as well as Word numbering is ambiguous. Never
            # silently produce two labels or guess which one the user intended.
            stripped = visible.lstrip()
            if (
                detect_numbering_token(stripped) is not None
                or strip_heading_numbering(stripped) != stripped
            ):
                raise ValueError("NUMBERING_ANCHOR_CONFLICTING_PREFIX")
        if not paragraph.runs:
            paragraph.add_run("")
        first_run = paragraph.runs[0]._element
        prefix_run = OxmlElement("w:r")
        properties = OxmlElement("w:rPr")
        fonts = OxmlElement("w:rFonts")
        for attr in ("w:eastAsia", "w:ascii", "w:hAnsi", "w:cs"):
            fonts.set(qn(attr), rule.font)
        fonts.set(qn("w:hint"), "eastAsia")
        properties.append(fonts)
        size = OxmlElement("w:sz")
        size.set(qn("w:val"), str(int(rule.font_size_pt * 2)))
        properties.append(size)
        if rule.bold:
            properties.append(OxmlElement("w:b"))
        prefix_run.append(properties)
        text_node = OxmlElement("w:t")
        if self.prefix[0].isspace() or self.prefix[-1].isspace():
            text_node.set(qn("xml:space"), "preserve")
        text_node.text = self.prefix
        prefix_run.append(text_node)
        first_run.addprevious(prefix_run)
        self.numbering_written = True
        return True
