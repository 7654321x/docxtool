"""Paper DOCX writer's private capability boundary.

External callers retain apps.paper.engine.docx_writer as the compatibility API.
This package groups low-level rules and resolved TOC style/field mechanics.
"""

from .toc_contract import build_toc_format_contract
from .toc_styles import apply_template_toc_styles_to_document

__all__ = ["build_toc_format_contract", "apply_template_toc_styles_to_document"]
