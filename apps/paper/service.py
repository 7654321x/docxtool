"""Public business facade for paper recognition and DOCX formatting."""

from __future__ import annotations

from pathlib import Path

from .errors import PaperDocumentError, PaperError, PaperRenderError
from .models import PaperAnalysis, PaperNode, PaperNodeKind
from .templates import load_template
from .core.models import DocumentData, FormatConfig
from .engine.classifier import classify_document
from .engine.docx_reader import read_docx
from .engine.docx_writer import apply_template_toc_styles, write_docx
from .engine.formatter import apply_numbering, apply_styles
from .engine.layout_planner import plan_layout
from .engine.punctuation import apply_punctuation_fix
from .engine.special_numbering import apply_endnotes, apply_figure_table_formula_numbering
from .engine.toc import apply_toc
from .infra.logging_utils import bind_log_context, log_event, log_stage


_TYPE_TO_KIND = {
    "cover": PaperNodeKind.COVER,
    "title": PaperNodeKind.TITLE,
    "body": PaperNodeKind.BODY,
    "passthrough": PaperNodeKind.COVER,
    "chinese_abstract": PaperNodeKind.ABSTRACT,
    "chinese_abstract_text": PaperNodeKind.ABSTRACT,
    "chinese_abstract_body": PaperNodeKind.ABSTRACT,
    "chinese_abstract_key": PaperNodeKind.ABSTRACT_KEYWORDS,
    "english_abstract": PaperNodeKind.ENGLISH_ABSTRACT,
    "english_abstract_text": PaperNodeKind.ENGLISH_ABSTRACT,
    "english_abstract_body": PaperNodeKind.ENGLISH_ABSTRACT,
    "english_abstract_key": PaperNodeKind.ENGLISH_KEYWORDS,
    "toc": PaperNodeKind.TOC,
    "toc1": PaperNodeKind.TOC,
    "toc2": PaperNodeKind.TOC,
    "toc3": PaperNodeKind.TOC,
    "toc4": PaperNodeKind.TOC,
    "toc_entry": PaperNodeKind.TOC,
    "toc_field": PaperNodeKind.TOC,
    "figure": PaperNodeKind.FIGURE,
    "figure_caption": PaperNodeKind.FIGURE,
    "table": PaperNodeKind.TABLE,
    "table_caption": PaperNodeKind.TABLE,
    "table_header": PaperNodeKind.TABLE,
    "table_body": PaperNodeKind.TABLE,
    "equation": PaperNodeKind.EQUATION,
    "conclusion": PaperNodeKind.CONCLUSION,
    "conclusion_body": PaperNodeKind.BODY,
    "references": PaperNodeKind.REFERENCES,
    "references_entry": PaperNodeKind.REFERENCES,
    "acknowledgments": PaperNodeKind.ACKNOWLEDGMENTS,
    "acknowledgments_body": PaperNodeKind.ACKNOWLEDGMENTS,
    "afterword": PaperNodeKind.AFTERWORD,
    "afterword_body": PaperNodeKind.AFTERWORD,
    "appendix": PaperNodeKind.APPENDIX,
    "appendix_body": PaperNodeKind.APPENDIX,
    "signature": PaperNodeKind.BODY,
    "date": PaperNodeKind.BODY,
    "footnote": PaperNodeKind.BODY,
    "endnote": PaperNodeKind.BODY,
}


def _toc_level_for_paragraph(type_id: str, meta: dict[str, object]) -> int | None:
    configured = meta.get("toc_level")
    if isinstance(configured, int) and 1 <= configured <= 4:
        return configured
    if type_id in {"toc1", "toc2", "toc3", "toc4"}:
        return int(type_id[-1])
    return None


class PaperService:
    """Own paper recognition and rendering without importing WPS or web code."""

    def source_physical_paragraphs(
        self, source_path: str | Path
    ) -> tuple[tuple[int, str], ...]:
        """Return source paragraph anchors for a host-neutral binding pass.

        The index is the physical body-block index used by the paper reader,
        not a WPS paragraph index.  Table blocks are intentionally excluded;
        the host binder only aligns ordinary document paragraphs and must not
        turn a table's fallback node index into an editable paragraph range.
        """
        source = self._require_docx(source_path)
        try:
            document = read_docx(source)
        except PaperError:
            raise
        except Exception as exc:
            raise PaperDocumentError("PAPER_IMPORT_FAILED") from exc
        result: list[tuple[int, str]] = []
        for paragraph in document.paragraphs:
            source_index = paragraph.meta.get("source_paragraph_index")
            if (
                isinstance(source_index, bool)
                or not isinstance(source_index, int)
                or paragraph.meta.get("block_type") == "table"
            ):
                continue
            raw_text = paragraph.meta.get("raw_text")
            if not isinstance(raw_text, str):
                raw_text = paragraph.text
            result.append((source_index, raw_text))
        return tuple(result)

    def analyze(
        self,
        source_path: str | Path,
        template_id: str,
        *,
        config: FormatConfig | None = None,
    ) -> PaperAnalysis:
        source = self._require_docx(source_path)
        config = config or load_template(template_id)
        with bind_log_context(stage="paper_recognition", template_id=template_id):
            document = self._read_and_classify(source, config)
            nodes = self._build_nodes(document)
            warnings = self._structure_warnings(nodes, document)
            result = PaperAnalysis(
                template_id=template_id,
                template_version=config.version,
                paragraph_count=len(document.paragraphs),
                nodes=tuple(nodes),
                warnings=tuple(warnings),
            )
            log_event(
                "paper.analysis.complete",
                paragraph_count=result.paragraph_count,
                node_count=len(result.nodes),
                heading_count=result.heading_count,
                warning_count=len(result.warnings),
            )
            return result

    def format(
        self,
        source_path: str | Path,
        output_path: str | Path,
        template_id: str,
        *,
        config: FormatConfig | None = None,
    ):
        source = self._require_docx(source_path)
        target = Path(output_path).expanduser().resolve()
        if target.suffix.lower() != ".docx" or target == source:
            raise PaperDocumentError("PAPER_OUTPUT_INVALID")
        config = config or load_template(template_id)
        with bind_log_context(stage="paper_pipeline", template_id=template_id):
            document = self._read_and_classify(source, config)
            with log_stage("normalization", engine="PaperNormalizer", module="PaperService", event="paper.normalize"):
                document = apply_punctuation_fix(document, config)
                document = apply_numbering(document, config)
                document = apply_endnotes(
                    apply_figure_table_formula_numbering(document, config), config
                )
                document = apply_toc(document, config)
                document = apply_styles(document, config)
            layout = plan_layout(document, config)
            try:
                written = write_docx(document, layout, config, target)
                apply_template_toc_styles(written, config)
            except Exception as exc:
                target.unlink(missing_ok=True)
                raise PaperRenderError("PAPER_RENDER_FAILED") from exc
            log_event(
                "paper.render.complete",
                paragraph_count=len(document.paragraphs),
                layout_step_count=len(layout.steps),
            )
            return {
                "input_path": source,
                "output_path": written,
                "template_id": template_id,
                "template_version": config.version,
                "paragraph_count": len(document.paragraphs),
                "heading_count": sum(
                    paragraph.type_id.startswith("heading")
                    for paragraph in document.paragraphs
                ),
                "warnings": ["PAPER_FIELDS_DEFERRED_TO_WPS"],
            }

    @staticmethod
    def _require_docx(path: str | Path) -> Path:
        source = Path(path).expanduser().resolve()
        if source.suffix.lower() != ".docx":
            raise PaperDocumentError("PAPER_DOCX_REQUIRED")
        if not source.is_file():
            raise PaperDocumentError("PAPER_INPUT_NOT_FOUND")
        return source

    @staticmethod
    def _read_and_classify(source: Path, config: FormatConfig) -> DocumentData:
        try:
            with log_stage("import", engine="PaperImporter", module="PaperService", event="paper.import"):
                document = read_docx(source, config)
            with log_stage("recognition", engine="PaperRecognizer", module="PaperService", event="paper.recognition"):
                return classify_document(document, config)
        except PaperError:
            raise
        except Exception as exc:
            raise PaperDocumentError("PAPER_IMPORT_FAILED") from exc

    @staticmethod
    def _build_nodes(document: DocumentData) -> list[PaperNode]:
        nodes: list[PaperNode] = []
        heading_stack: list[tuple[int, str]] = []
        for index, paragraph in enumerate(document.paragraphs):
            type_id = paragraph.type_id
            kind = _TYPE_TO_KIND.get(type_id, PaperNodeKind.UNKNOWN)
            if type_id.startswith("heading") and type_id[-1:].isdigit():
                level = int(type_id[-1])
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                parent_id = heading_stack[-1][1] if heading_stack else None
                kind = PaperNodeKind.HEADING
                node_id = f"paper-node-{index}"
                heading_stack.append((level, node_id))
            else:
                level = _toc_level_for_paragraph(type_id, paragraph.meta) if kind is PaperNodeKind.TOC else None
                parent_id = heading_stack[-1][1] if heading_stack else None
                node_id = f"paper-node-{index}"
            source_metadata = paragraph.meta.get("source_paragraph_index")
            source_index = source_metadata if isinstance(source_metadata, int) else index
            source_paragraph_index = (
                source_index if paragraph.meta.get("block_type") != "table" else None
            )
            if kind is PaperNodeKind.UNKNOWN:
                confidence = 0.0
            elif kind is PaperNodeKind.BODY:
                confidence = 0.75
            else:
                confidence = 1.0
            nodes.append(
                PaperNode(
                    node_id=node_id,
                    kind=kind,
                    paragraph_index=source_index,
                    level=level,
                    confidence=confidence,
                    evidence=(f"type:{type_id}",),
                    label=paragraph.text.strip(),
                    parent_id=parent_id,
                    source_paragraph_index=source_paragraph_index,
                )
            )
        return nodes

    @staticmethod
    def _structure_warnings(nodes: list[PaperNode], document: DocumentData) -> list[str]:
        warnings: list[str] = []
        if not nodes:
            warnings.append("PAPER_DOCUMENT_EMPTY")
        if not any(node.kind is PaperNodeKind.HEADING for node in nodes):
            warnings.append("PAPER_HEADING_NOT_FOUND")
        if any(node.kind is PaperNodeKind.UNKNOWN for node in nodes):
            warnings.append("PAPER_UNKNOWN_CONTENT_PRESENT")
        if any(not paragraph.text.strip() for paragraph in document.paragraphs):
            warnings.append("PAPER_BLANK_PARAGRAPHS_PRESENT")
        return warnings


__all__ = ["PaperError", "PaperService"]
