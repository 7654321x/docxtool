from __future__ import annotations

import zipfile
from copy import deepcopy
from pathlib import Path

from docx import Document as DocxDocument
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph
from docxtool.document.importing.physical_document import (
    PhysicalDocument,
    iter_physical_blocks,
)
from docxtool.document.importing.binding_view import (
    is_blank_binding_text,
    raw_binding_text,
)
from docxtool.ooxml import parse_xml
from docxtool.logging_evidence import failure_description, failure_facts

from ..core.models import DocumentData, FormatConfig, ParagraphData
from ..infra.logging_utils import log_event
from ..recognition.physical import read_physical_facts
from .physical_text import (
    normalize_footnote_markers as _normalize_footnote_markers,
    clean_footnote_text as _clean_footnote_text,
)
from .docx_assets import has_relationship_references


def _iter_body_blocks(docx, *, physical_blocks=None):
    """Adapt one shared physical view to Paper's paragraph/table objects."""
    blocks = physical_blocks if physical_blocks is not None else iter_physical_blocks(
        docx, expand_sdt=True
    )
    for physical in blocks:
        if physical.kind == "paragraph":
            yield Paragraph(physical.element, docx), physical.container_metadata()
        elif physical.kind == "table":
            yield Table(physical.element, docx), physical.container_metadata()


def _footnote_texts(path: Path) -> dict[int, str]:
    try:
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("word/footnotes.xml")
    except KeyError:
        # A document without a footnotes part is normal.
        return {}
    except (FileNotFoundError, zipfile.BadZipFile) as exc:
        log_event(
            "paper.import.footnotes.read.failed.diagnostic",
            level="DEBUG", stage="footnote_read",
            reason_summary=failure_description(exc), **failure_facts(exc),
        )
        log_event(
            "paper.import.footnotes.read.failed",
            level="WARNING", stage="footnote_read",
            reason_summary="脚注读取失败，沿用无脚注文本的兼容处理；请核对源文档状态",
        )
        return {}

    root = parse_xml(xml)
    notes: dict[int, str] = {}
    for footnote in root.findall(qn("w:footnote")):
        raw_id = footnote.get(qn("w:id"))
        if raw_id is None:
            continue
        fn_id = int(raw_id)
        if fn_id < 0:
            continue
        footnote_type = footnote.get(qn("w:type"))
        text = _clean_footnote_text(
            "".join(
                footnote.xpath(
                    ".//w:t/text()",
                    namespaces={"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"},
                )
            ).strip()
        )
        if fn_id == 0 and (footnote_type == "continuationSeparator" or not text):
            continue
        if not text:
            continue
        notes[fn_id] = text
    return notes


def _paragraph_text(paragraph: Paragraph, footnotes: dict[int, str] | None = None) -> tuple[str, list[int]]:
    footnotes = footnotes or {}
    parts: list[str] = []
    footnote_ids: list[int] = []
    for elem in paragraph._p.iter():
        if elem.tag == qn("w:t"):
            parts.append(elem.text or "")
        elif elem.tag == qn("w:tab"):
            parts.append("\t")
        elif elem.tag == qn("w:br"):
            parts.append("\n")
        elif elem.tag == qn("w:footnoteReference"):
            raw_id = elem.get(qn("w:id"))
            if raw_id and raw_id.lstrip("-").isdigit():
                fn_id = int(raw_id)
                if fn_id > 0 or fn_id in footnotes:
                    footnote_ids.append(fn_id)
                    parts.append(f"[{fn_id}]")
    return _normalize_footnote_markers("".join(parts).strip()), footnote_ids


def _binding_raw_text(paragraph: Paragraph) -> str:
    """Compatibility facade for shared physical WPS comparison text."""
    return raw_binding_text(paragraph._p)


def _field_instructions(paragraph: Paragraph) -> str:
    return " ".join(
        str(value).strip()
        for value in paragraph._p.xpath(".//w:instrText/text()")
        if str(value).strip()
    )


def _is_blank_text(text: str) -> bool:
    """Compatibility facade for shared physical blank-text determination."""
    return is_blank_binding_text(text)


def _table_text(table: Table) -> str:
    rows: list[str] = []
    for row in table.rows:
        cells = [" ".join(paragraph.text.strip() for paragraph in cell.paragraphs if paragraph.text.strip()) for cell in row.cells]
        rows.append(" | ".join(cell for cell in cells if cell))
    return "\n".join(row for row in rows if row).strip()


def read_physical_docx(
    path: str | Path,
    *,
    _physical_document: PhysicalDocument | None = None,
) -> DocumentData:
    """Read physical DOCX facts only; never decide semantic type or discard blanks."""
    source_path = Path(path)
    docx = (
        _physical_document.owner if _physical_document is not None
        else DocxDocument(str(source_path))
    )
    footnotes = _footnote_texts(source_path)
    paragraphs: list[ParagraphData] = []

    blocks = _physical_document.blocks if _physical_document is not None else None
    for index, (block, container_meta) in enumerate(
        _iter_body_blocks(docx, physical_blocks=blocks), start=1
    ):
        if isinstance(block, Paragraph):
            text, footnote_ids = _paragraph_text(block, footnotes)
            binding_raw_text = _binding_raw_text(block)
            has_assets = has_relationship_references(block._p)
            # Native equations have m:t instead of w:t and no relationship ID.
            # Keep the enclosing paragraph intact, including any inline anchors.
            has_math = next(block._p.iter(qn("m:oMath")), None) is not None
            style_name = block.style.name if block.style is not None else ""
            field_instructions = _field_instructions(block)
            meta = {
                "raw_text": text,
                "binding_raw_text": binding_raw_text,
                "style_name": style_name,
                "physical_facts": read_physical_facts(block),
                "source_paragraph_index": index - 1,
                "cover_original_xml": deepcopy(block._p),
                "is_blank": not has_math and _is_blank_text(text),
                "has_math": has_math,
                **container_meta,
            }
            if field_instructions:
                meta["field_instructions"] = field_instructions
            if has_assets:
                meta["original_xml"] = deepcopy(block._p)
                meta["block_type"] = "paragraph"
                meta["asset_source_part"] = docx.part
                meta["asset_passthrough"] = True
            if footnote_ids:
                meta["footnotes"] = {fn_id: footnotes.get(fn_id, "") for fn_id in footnote_ids}
            paragraphs.append(
                ParagraphData(
                    id=f"p{index}",
                    text=text,
                    type_id="body",
                    meta=meta,
                )
            )
        else:
            text = _table_text(block)
            table_xml = deepcopy(block._tbl)
            has_assets = has_relationship_references(table_xml)
            meta = {
                "raw_text": text,
                "original_xml": table_xml,
                "block_type": "table",
                "source_paragraph_index": None,
            }
            if has_assets:
                meta["asset_source_part"] = docx.part
            paragraphs.append(
                ParagraphData(
                    id=f"tbl{index}",
                    text=text,
                    type_id="body",
                    meta={**meta, **container_meta},
                )
            )

    return DocumentData(
        paragraphs=paragraphs,
        footnotes=footnotes,
        meta={
            "source_path": str(source_path),
            "math_count": sum(1 for _ in docx.element.body.iter(qn("m:oMath"))),
        },
    )


def read_docx(
    path: str | Path,
    config: FormatConfig | None = None,
    *,
    _physical_document: PhysicalDocument | None = None,
) -> DocumentData:
    """Compatibility facade: physical import followed by Legacy initial recognition.

    PaperService uses `read_physical_docx` directly and delegates final
    authority to the recognition domain. Legacy callers still observe the
    historical `read_docx` recognition result.
    """
    from ..recognition.legacy import recognize_imported_document

    source_path = Path(path)
    log_event("read_docx.start", path=source_path)
    result = read_physical_docx(source_path, _physical_document=_physical_document)
    recognize_imported_document(result, config)
    type_counts = {
        type_id: sum(1 for paragraph in result.paragraphs if paragraph.type_id == type_id)
        for type_id in sorted({paragraph.type_id for paragraph in result.paragraphs})
    }
    log_event(
        "read_docx.done",
        path=source_path,
        paragraph_count=len(result.paragraphs),
        footnote_count=len(result.footnotes),
        type_counts=type_counts,
    )
    return result
