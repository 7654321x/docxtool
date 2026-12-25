"""DOCX 物理导入层辅助包。"""

from docxtool.document.importing.features import extract_paragraph_features
from docxtool.document.importing.numbering import is_auto_numbered_item
from docxtool.document.importing.physical_document import (
    PhysicalBlock, PhysicalDocument, iter_physical_blocks, load_physical_document,
)
from docxtool.document.importing.source_map import (
    SourceAnchor, SourceMap, LogicalSourceSpan,
)
from docxtool.document.importing.binding_view import (
    BindingEntry, BindingView, build_binding_view,
)
from docxtool.document.importing.physical_facts import PhysicalParagraphFacts, read_physical_facts
from docxtool.document.importing.reader import open_docx_document, read_body_blocks
from docxtool.document.importing.relationships import repair_broken_rels

__all__ = [
    "PhysicalBlock",
    "PhysicalDocument",
    "load_physical_document",
    "SourceAnchor",
    "SourceMap",
    "LogicalSourceSpan",
    "BindingEntry",
    "BindingView",
    "build_binding_view",
    "PhysicalParagraphFacts",
    "read_physical_facts",
    "iter_physical_blocks",
    "extract_paragraph_features",
    "is_auto_numbered_item",
    "open_docx_document",
    "read_body_blocks",
    "repair_broken_rels",
]
