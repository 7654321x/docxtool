"""Single physical DOCX pre-import gate.

This document-layer owner performs only immutable verification and narrowly
safe package repairs. It does not import the application or formatting engine.
"""

from __future__ import annotations

import logging
import shutil
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator, Optional

from docxtool.document.diagnostics.logging import log_event
from docxtool.security import DocxIntegrityError, validate_docx_integrity

from .relationships import (
    RepairUnsafeError,
    repair_broken_rels,
    repair_dangling_invisible_drawings,
    sanitize_unsafe_external_hyperlinks,
    strip_external_attached_template,
)


_LOGGER = logging.getLogger("docx_tool.document.import.preflight")


class DocumentPhysicalPreflightError(ValueError):
    """Failure code for a pre-import problem; no source file path included."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class PreparedDocx:
    path: Path
    actions: tuple[str, ...] = ()


@contextmanager
def prepare_docx(
    source: str | Path,
    *,
    repair_broken_rels_func: Optional[Callable[[str], str]] = None,
    document_validate: Callable = validate_docx_integrity,
) -> Iterator[PreparedDocx]:
    """Prepare one DOCX, keep staging alive within scope, fail closed.

    Safe recoveries: unreferenced ../NULL relationship removal, verifiably
    empty zero-height placeholders pointing to absent images, removal of
    forbidden hyperlink targets while preserving visible link text, and
    detaching an inert external template without resolving its target.
    Visible or described images and note parts are never discarded.
    """
    original = Path(source).expanduser().resolve()
    if not original.is_file():
        raise DocumentPhysicalPreflightError("DOCUMENT_SOURCE_MISSING")
    if original.suffix.lower() != ".docx":
        raise DocumentPhysicalPreflightError("DOCUMENT_FORMAT_UNSUPPORTED")

    with tempfile.TemporaryDirectory(prefix="docxtool-preflight-") as workspace:
        directory = Path(workspace)
        current = original
        actions: list[str] = []
        extra_repair_path: Optional[Path] = None
        try:
            # One pass per known remediation and a final full validation.
            for attempt in range(5):
                try:
                    document_validate(current)
                    break
                except DocxIntegrityError as exc:
                    log_event(
                        _LOGGER,
                        logging.DEBUG,
                        "document.import.preflight.validation.issue",
                        "文档预检发现需要处理的结构问题",
                        module="document",
                        component="import",
                        fields={"stage": "validation", "error_code": exc.code, "attempt": attempt + 1},
                    )
                    if exc.code == "MISSING_REL_TARGET":
                        staged = directory / f"repair-source-{attempt}.docx"
                        shutil.copyfile(str(current), str(staged))
                        repair = repair_broken_rels_func or repair_broken_rels
                        try:
                            repaired = Path(repair(str(staged))).resolve()
                        except RepairUnsafeError as unsafe:
                            raise DocumentPhysicalPreflightError(unsafe.code) from unsafe
                        if repaired in {staged, original} or not repaired.is_file():
                            raise DocumentPhysicalPreflightError("DOCUMENT_REPAIR_FAILED")
                        if repaired.parent != directory:
                            extra_repair_path = repaired
                        current = repaired
                        actions.append("null-relationship-repaired")
                    elif exc.code == "UNRESOLVED_XML_REL_ID":
                        staged = directory / f"dangling-placeholder-{attempt}.docx"
                        try:
                            count = repair_dangling_invisible_drawings(current, staged)
                        except RepairUnsafeError as unsafe:
                            raise DocumentPhysicalPreflightError(unsafe.code) from unsafe
                        if not count:
                            raise DocumentPhysicalPreflightError("DOCUMENT_REPAIR_REFERENCED_PART") from exc
                        current = staged
                        actions.append("dangling-invisible-drawing")
                        log_event(_LOGGER, logging.INFO, "document.import.preflight.empty_placeholder",
                                  "在临时副本移除无实际内容的零高图片占位，重新核验文档",
                                  module="document", component="import",
                                  fields={"stage": "repair", "structure_node_count": count})
                    elif exc.code == "UNSAFE_EXTERNAL_RELATIONSHIP":
                        sanitized = directory / f"safe-external-{attempt}.docx"
                        try:
                            count = strip_external_attached_template(current, sanitized)
                            hyperlink = not count and sanitize_unsafe_external_hyperlinks(current, sanitized)
                        except RepairUnsafeError as unsafe:
                            raise DocumentPhysicalPreflightError(unsafe.code) from unsafe
                        if not (count or hyperlink):
                            raise DocumentPhysicalPreflightError("DOCUMENT_UNSAFE_EXTERNAL_PART") from exc
                        current = sanitized
                        if count:
                            actions.append("external-template-detached")
                            log_event(_LOGGER, logging.INFO, "document.import.preflight.external_template",
                                      "在临时副本分离外部模板链接，未访问目标，重新核验文档",
                                      module="document", component="import",
                                      fields={"stage": "repair", "structure_node_count": count})
                        else:
                            actions.append("unsafe-external-hyperlink")
                    else:
                        raise DocumentPhysicalPreflightError("DOCUMENT_DOCX_INVALID") from exc
            else:
                raise DocumentPhysicalPreflightError("DOCUMENT_REPAIR_VALIDATION_FAILED")
        except DocumentPhysicalPreflightError:
            raise
        except Exception as exc:
            raise DocumentPhysicalPreflightError("DOCUMENT_DOCX_INVALID") from exc
        else:
            # Only physical-preflight errors are converted; consumer errors pass through.
            yield PreparedDocx(current, tuple(actions))
        finally:
            if extra_repair_path is not None:
                try:
                    extra_repair_path.unlink()
                except OSError as exc:
                    log_event(
                        _LOGGER,
                        logging.WARNING,
                        "document.import.preflight.cleanup.failed",
                        "文档预检修复临时文件清理失败",
                        module="document",
                        component="import",
                        fields={"stage": "extra_repair_cleanup"},
                        error=exc,
                    )
