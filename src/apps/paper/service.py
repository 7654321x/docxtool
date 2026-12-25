"""Public business facade for paper recognition and DOCX formatting."""

from __future__ import annotations

from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Callable, Optional
from zipfile import ZipFile

from docx import Document as DocxDocument
from docx.oxml.ns import qn
from docxtool.application.document_pipeline import DocumentPipeline
from docxtool.document.importing.physical_document import load_physical_document
from docxtool.document.importing.binding_view import build_binding_view
from docxtool.ooxml import parse_xml
from docxtool.security import validate_docx_integrity

from .errors import PaperDocumentError, PaperError, PaperRenderError
from .models import PaperAnalysis, PaperNode, PaperNodeKind
from .templates import load_template
from .core.models import DocumentData, FormatConfig
from .engine.docx_reader import read_docx, read_physical_docx
from .recognition.legacy import recognize_authoritative_document
from .recognition.binding_policy import post_front_blank_binding
from .engine.docx_writer import (
    apply_template_toc_styles,
    build_toc_format_contract,
    write_docx,
)
from .engine.formatter import apply_numbering, apply_styles
from .engine.layout_planner import plan_layout
from .engine.punctuation import apply_punctuation_fix
from .engine.special_numbering import apply_endnotes, apply_figure_table_formula_numbering
from .engine.toc import apply_toc
from .recognition import PaperRecognitionV2Error, PaperShadowResult, recognize_shadow
from .infra.logging_utils import bind_log_context, log_event, log_stage
from docxtool.logging_evidence import failure_description, failure_facts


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
    "references_category": PaperNodeKind.REFERENCES,
    "acknowledgments": PaperNodeKind.ACKNOWLEDGMENTS,
    "acknowledgments_body": PaperNodeKind.ACKNOWLEDGMENTS,
    "afterword": PaperNodeKind.AFTERWORD,
    "afterword_body": PaperNodeKind.AFTERWORD,
    "originality_statement": PaperNodeKind.BODY,
    "originality_statement_body": PaperNodeKind.BODY,
    "authorization": PaperNodeKind.BODY,
    "authorization_body": PaperNodeKind.BODY,
    "introduction": PaperNodeKind.BODY,
    "introduction_body": PaperNodeKind.BODY,
    "appendix": PaperNodeKind.APPENDIX,
    "appendix_body": PaperNodeKind.APPENDIX,
    "appendix_subheading": PaperNodeKind.APPENDIX,
    "signature": PaperNodeKind.BODY,
    "date": PaperNodeKind.BODY,
    "footnote": PaperNodeKind.BODY,
    "endnote": PaperNodeKind.BODY,
}

_EXACT_BODY_TITLE_TYPES = {
    "introduction",
    "originality_statement",
    "authorization",
}


def _toc_level_for_paragraph(type_id: str, meta: dict[str, object]) -> int | None:
    configured = meta.get("toc_level")
    if isinstance(configured, int) and 1 <= configured <= 4:
        return configured
    if type_id in {"toc1", "toc2", "toc3", "toc4"}:
        return int(type_id[-1])
    return None


def _verify_rendered_package(path: Path, expected_math: int) -> None:
    validate_docx_integrity(path)
    if not expected_math:
        return
    with ZipFile(path) as package:
        root = parse_xml(package.read("word/document.xml"))
    actual_math = sum(1 for _ in root.iter(qn("m:oMath")))
    matches = actual_math == expected_math
    log_event(
        "paper.math.verify", level="INFO" if matches else "ERROR", stage="verify",
        source_math_count=expected_math, output_math_count=actual_math,
        result="OK" if matches else "FAIL",
    )
    if not matches:
        raise PaperRenderError("PAPER_MATH_COUNT_MISMATCH")


class PaperService:
    """Own paper recognition and rendering without importing WPS or web code."""

    def __init__(self, *, shadow_diagnostics: bool = False) -> None:
        # Production uses one authoritative recognizer. V2 is opt-in diagnostics.
        self._shadow_diagnostics = bool(shadow_diagnostics)

    def source_physical_paragraphs(
        self, source_path: str | Path
    ) -> tuple[tuple[int, str], ...]:
        """Compatibility facade: source indexes only, no Host Range assumptions."""
        anchors, _source_map = self.source_binding_view(source_path)
        return anchors

    def source_binding_view(self, source_path: str | Path):
        """Return (legacy binding anchors, SourceMap) from one physical snapshot.

        SourceMap identities do not encode WPS Range positions. Only SDK binder
        and the host's independent Range readback can validate them.
        """
        source = self._require_docx(source_path)
        pipeline = DocumentPipeline("paper", "bind")
        try:
            document = pipeline.run_stage(
                "acquire", lambda: DocxDocument(str(source))
            )
            physical = pipeline.run_stage(
                "import",
                lambda: load_physical_document(document, expand_sdt=True),
            )
            binding = build_binding_view(physical)
            if not binding.has_blank_candidates:
                return binding.legacy_source_paragraphs(), physical.source_map
            # Only post-front, plain blank paragraphs are provably discarded
            # by Legacy. Keep every other ambiguous case on the old authority.
            fast_anchors = post_front_blank_binding(physical, binding)
            if fast_anchors is not None:
                return fast_anchors, physical.source_map
            # Contextual blank preservation stays owned by Paper recognition.
            # Reuse the same document and XML view rather than opening again.
            classified = pipeline.run_stage(
                "recognize",
                lambda: read_docx(source, _physical_document=physical),
            )
            return tuple(
                (p.meta["source_paragraph_index"], p.meta["binding_raw_text"])
                for p in classified.paragraphs
                if p.meta.get("block_type") != "table"
                and isinstance(p.meta.get("source_paragraph_index"), int)
            ), physical.source_map
        except PaperError:
            raise
        except Exception as exc:
            log_event("paper.binding.failed.diagnostic", level="DEBUG",
                      reason_summary=failure_description(exc), **failure_facts(exc))
            log_event("paper.binding.failed", level="ERROR",
                      reason_summary=failure_description(exc))
            raise PaperDocumentError("PAPER_IMPORT_FAILED") from exc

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
            pipeline = DocumentPipeline("paper", "recognize")
            document = self._read_and_classify(
                source, config, shadow_diagnostics=self._shadow_diagnostics,
                pipeline=pipeline,
            )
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
        recognition_relay: Optional[Callable[[DocumentData, str], DocumentData]] = None,
    ):
        source = self._require_docx(source_path)
        target = Path(output_path).expanduser().resolve()
        if target.suffix.lower() != ".docx" or target == source or (target.exists() and target.samefile(source)):
            raise PaperDocumentError("PAPER_OUTPUT_INVALID")
        config = config or load_template(template_id)
        with bind_log_context(stage="paper_pipeline", template_id=template_id):
            pipeline = DocumentPipeline("paper", "format")
            document = self._read_and_classify(
                source, config, shadow_diagnostics=self._shadow_diagnostics,
                pipeline=pipeline,
            )

            expected_math = document.meta.get("math_count", 0)
            if recognition_relay is not None:
                document = recognition_relay(document, "paper")

            def normalize_paper():
                with log_stage("normalization", engine="PaperNormalizer", module="PaperService", event="paper.normalize"):
                    normalized = apply_punctuation_fix(document, config)
                    normalized = apply_numbering(normalized, config)
                    normalized = apply_endnotes(
                        apply_figure_table_formula_numbering(normalized, config), config
                    )
                    normalized = apply_toc(normalized, config)
                    return apply_styles(normalized, config)

            document = pipeline.run_stage("normalize", normalize_paper)
            layout = pipeline.run_stage("plan", lambda: plan_layout(document, config))
            staging = None
            stage = "stage_output"
            try:
                # Publish only a complete package. An earlier result at target
                # is never the scratch file, including on Windows.
                target.parent.mkdir(parents=True, exist_ok=True)
                with NamedTemporaryFile(dir=target.parent, prefix=".paper-", suffix=".docx", delete=False) as scratch:
                    staging = Path(scratch.name)

                def render_paper():
                    write_docx(document, layout, config, staging)
                    apply_template_toc_styles(staging, config)

                stage = "render"
                pipeline.run_stage("render", render_paper)
                stage = "verify"
                pipeline.run_stage("verify", lambda: _verify_rendered_package(staging, expected_math))
                toc_styles = build_toc_format_contract(config)
                stage = "publish"
                staging.replace(target)
            except Exception as exc:
                log_event(
                    "paper.render.failed.diagnostic", level="DEBUG",
                    stage=stage, output_file_present=target.is_file(),
                    reason_summary=failure_description(exc), **failure_facts(exc),
                )
                log_event("paper.render.failed", level="ERROR", stage=stage,
                          reason_summary=failure_description(exc))
                try:
                    if staging is not None:
                        staging.unlink(missing_ok=True)
                except OSError as cleanup_exc:
                    log_event(
                        "paper.render.cleanup.failed.diagnostic",
                        level="DEBUG",
                        stage="render_cleanup",
                        reason_summary=failure_description(cleanup_exc),
                        **failure_facts(cleanup_exc),
                    )
                    log_event(
                        "paper.render.cleanup.failed",
                        level="WARNING",
                        stage="render_cleanup",
                        error_code="PAPER_RENDER_CLEANUP_FAILED",
                        error_type=type(cleanup_exc).__name__,
                    )
                raise PaperRenderError("PAPER_RENDER_FAILED") from exc
            log_event(
                "paper.render.complete",
                paragraph_count=len(document.paragraphs),
                layout_step_count=len(layout.steps),
            )
            return {
                "input_path": source,
                "output_path": target,
                "template_id": template_id,
                "template_version": config.version,
                "paragraph_count": len(document.paragraphs),
                "heading_count": sum(
                    paragraph.type_id.startswith("heading")
                    for paragraph in document.paragraphs
                ),
                "warnings": ["PAPER_FIELDS_DEFERRED_TO_WPS"],
                "paper_toc_styles": toc_styles,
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
    def _read_and_classify(
        source: Path, config: FormatConfig, *, shadow_diagnostics: bool = False,
        pipeline: DocumentPipeline | None = None,
    ) -> DocumentData:
        pipeline = pipeline or DocumentPipeline("paper", "recognize")
        try:
            with log_stage("import", engine="PaperImporter", module="PaperService", event="paper.import"):
                document = pipeline.run_stage("import", lambda: read_physical_docx(source))
            with log_stage("recognition", engine="PaperRecognizer", module="PaperService", event="paper.recognition"):
                classified = pipeline.run_stage(
                    "recognize", lambda: recognize_authoritative_document(document, config)
                )
        except PaperError:
            raise
        except Exception as exc:
            log_event("paper.import.failed.diagnostic", level="DEBUG",
                      stage="import_or_recognition", reason_summary=failure_description(exc),
                      **failure_facts(exc))
            log_event("paper.import.failed", level="ERROR",
                      reason_summary=failure_description(exc))
            raise PaperDocumentError("PAPER_IMPORT_FAILED") from exc

        if not shadow_diagnostics:
            return classified

        # Shadow is diagnostic-only. Keep its execution and reporting outside
        # the authoritative import/classification error boundary so a failure
        # in either optional stage cannot change the official result.
        try:
            shadow = recognize_shadow(classified, config)
            PaperService._log_shadow_result(shadow)
        except PaperRecognitionV2Error as exc:
            PaperService._log_shadow_failure(exc, error_code=exc.code)
        except Exception as exc:
            PaperService._log_shadow_failure(exc)
        return classified

    @staticmethod
    def _log_shadow_failure(exc: Exception, *, error_code: str = "PAPER_SHADOW_DIAGNOSTICS_FAILED") -> None:
        try:
            log_event(
                "paper.shadow.failed",
                level="ERROR",
                error_code=error_code,
                error_type=type(exc).__name__,
                result="SHADOW_ONLY",
                reason_summary=failure_description(exc),
                **failure_facts(exc),
            )
        except Exception:
            # Logging is also optional at this boundary; never turn a valid
            # authoritative result into a failed paper operation.
            return

    @staticmethod
    def _log_shadow_result(shadow: PaperShadowResult) -> None:
        different = [item for item in shadow.comparisons if not item.same]
        log_event(
            "paper.shadow.complete",
            paragraph_count=shadow.paragraph_count,
            same_count=shadow.same_count,
            different_count=shadow.different_count,
            diagnostic_count=len(shadow.diagnostics),
            different_paragraph_ids=[item.paragraph_id for item in different],
            result="SHADOW_ONLY",
        )
        for item in different:
            log_event(
                "paper.shadow.difference",
                paragraph_id=item.paragraph_id,
                existing_type=item.existing_type,
                shadow_type=item.shadow_type,
                selected_score=item.selected_score,
                decision_score=item.decision_score,
                runner_up_score=item.runner_up_score,
                decision_margin=item.decision_margin,
                candidate_summary=item.candidate_summary,
                evidence=item.evidence,
                result="DIFFERENT",
            )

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
            elif type_id in _EXACT_BODY_TITLE_TYPES:
                confidence = 1.0
            elif kind is PaperNodeKind.BODY:
                confidence = 0.75
            else:
                confidence = 1.0
            nodes.append(
                PaperNode(
                    node_id=node_id,
                    kind=kind,
                    paragraph_index=source_index,
                    type_id=type_id,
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
