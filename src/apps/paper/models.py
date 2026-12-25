"""Public models for paper recognition summaries and templates."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any


class PaperNodeKind(str, Enum):
    COVER = "cover"
    TITLE = "title"
    CONCLUSION = "conclusion"
    ABSTRACT = "abstract"
    ABSTRACT_KEYWORDS = "abstract_keywords"
    ENGLISH_ABSTRACT = "english_abstract"
    ENGLISH_KEYWORDS = "english_keywords"
    TOC = "toc"
    HEADING = "heading"
    BODY = "body"
    FIGURE = "figure"
    TABLE = "table"
    EQUATION = "equation"
    REFERENCES = "references"
    ACKNOWLEDGMENTS = "acknowledgments"
    AFTERWORD = "afterword"
    APPENDIX = "appendix"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class PaperTemplate:
    template_id: str
    name: str
    version: str
    source_path: Path
    config: dict[str, Any]


@dataclass(frozen=True)
class PaperNode:
    node_id: str
    kind: PaperNodeKind
    paragraph_index: int
    type_id: str = ""
    level: int | None = None
    confidence: float = 0.0
    evidence: tuple[str, ...] = ()
    label: str = ""
    parent_id: str | None = None
    source_paragraph_index: int | None = None


@dataclass(frozen=True)
class PaperAnalysis:
    template_id: str
    template_version: str
    paragraph_count: int
    nodes: tuple[PaperNode, ...]
    warnings: tuple[str, ...] = ()

    @property
    def heading_count(self) -> int:
        return sum(node.kind is PaperNodeKind.HEADING for node in self.nodes)
