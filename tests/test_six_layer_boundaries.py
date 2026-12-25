"""Six-stage document pipeline ownership and old-public-path compatibility.

The new directories are concrete owners, not duplicate converters/renderers.
"""

from __future__ import annotations

import ast
import inspect
import pickle
from pathlib import Path

from docxtool.application import conversion as legacy_conversion
from docxtool.application.formats import conversion as canonical_conversion
from docxtool.application.formats import registry as canonical_registry
from docxtool.document.engine import export_finalize, export_pipeline
from docxtool.document.engine import render_stage
from docxtool.document.exporting import finalize, pipeline


def test_format_layer_reexports_existing_public_objects():
    assert legacy_conversion.normalize_to_docx is canonical_conversion.normalize_to_docx
    assert legacy_conversion.ConvertedDocument is canonical_conversion.ConvertedDocument
    assert legacy_conversion.DocumentConversionError is canonical_conversion.DocumentConversionError
    assert legacy_conversion.ConverterRegistry is canonical_registry.ConverterRegistry
    assert legacy_conversion.normalize_to_docx.__module__ == "docxtool.application.conversion"
    assert legacy_conversion.ConverterRegistry.__module__ == "docxtool.application.conversion"


def test_format_layer_retains_pickle_identity():
    instance = legacy_conversion.ConverterRegistry()
    assert isinstance(pickle.loads(pickle.dumps(instance)), legacy_conversion.ConverterRegistry)
    error = legacy_conversion.DocumentConversionError("DOCUMENT_CONVERTER_UNAVAILABLE")
    assert pickle.loads(pickle.dumps(error)).code == error.code


def test_render_export_layer_is_single_implementation_with_patchable_legacy_facade():
    assert export_finalize.finalize_export is finalize.finalize_export
    assert export_pipeline.run_export is pipeline.run_export
    assert callable(render_stage.execute_render_stage)
    assert inspect.signature(export_pipeline.export_doc).parameters.keys() == {
        "doc_data": None,
        "rules": None,
        "settings": None,
        "output_path": None,
        "numbered_bold_enabled": None,
        "page_number_enabled": None,
        "numbering_options": None,
        "page_number_options": None,
        "signature_block_options": None,
        "table_format_options": None,
        "cleanup_options": None,
        "letterhead_options": None,
        "style_profile": None,
        "chinese_line_break_options": None,
        "_compatibility_module": None,
    }.keys()


def test_layer_owners_do_not_import_backward_into_facade():
    root = Path(__file__).resolve().parents[1] / "src/docxtool"
    for relative in (
        "application/formats/conversion.py",
        "application/formats/registry.py",
        "document/exporting/finalize.py",
        "document/exporting/pipeline.py",
        "document/engine/render_stage.py",
    ):
        path = root / relative
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imports = [
            (node.module or "")
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
        ]
        assert not any(name.endswith("application.conversion") for name in imports), relative
        assert not any(name.endswith("engine.export_pipeline") for name in imports), relative
        assert not any(name.endswith("engine.export_finalize") for name in imports), relative


def _stage_import_targets(source: str, package: str) -> list[str]:
    """Resolve both absolute and relative imports for layer-direction checks."""
    from importlib.util import resolve_name

    targets: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            targets.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = (
                resolve_name("." * node.level + (node.module or ""), package)
                if node.level
                else node.module or ""
            )
            targets.append(module)
            # "from .. import normalization" imports a module indirectly.
            targets.extend(module + "." + alias.name for alias in node.names)
    return targets


def test_document_stage_imports_only_reference_the_same_or_earlier_stages():
    """Do not invert pipeline direction: normalization -> recognition is allowed."""
    root = Path(__file__).resolve().parents[1] / "src/docxtool/document"
    stage_rank = {
        "importing": 0,
        "segmentation": 0,
        "recognition": 1,
        "normalization": 2,
        "engine": 3,
        "exporting": 4,
    }
    prefix = "docxtool.document."
    violations = []
    for stage, rank in stage_rank.items():
        for path in (root / stage).rglob("*.py"):
            relative = path.relative_to(root).with_suffix("")
            module_parts = relative.parts
            package_parts = (
                module_parts if path.stem == "__init__" else module_parts[:-1]
            )
            package = "docxtool.document." + ".".join(package_parts)
            for imported in _stage_import_targets(
                path.read_text(encoding="utf-8-sig"), package
            ):
                if not imported.startswith(prefix):
                    continue
                target_stage = imported[len(prefix):].split(".", 1)[0]
                if target_stage not in stage_rank or stage_rank[target_stage] <= rank:
                    continue
                relative_file = path.relative_to(root).as_posix()
                # These are explicitly documented old-entry compatibility
                # facades delegating to the exporting canonical owner.
                legacy_export_facades = {
                    "engine/export_pipeline.py",
                    "engine/export_finalize.py",
                }
                if (
                    stage == "engine"
                    and target_stage == "exporting"
                    and relative_file in legacy_export_facades
                ):
                    continue
                violations.append((relative_file, stage, target_stage))
    assert not violations, "Reverse document stage imports: {!r}".format(violations)


def test_document_stage_boundary_guard_includes_relative_imports():
    import_source = (
        "from ..engine import render_stage\n"
        "from docxtool.document.exporting import pipeline\n"
        "from ..recognition.colon import contains_colon\n"
    )
    imports = _stage_import_targets(
        import_source, "docxtool.document.normalization"
    )
    assert "docxtool.document.engine" in imports
    assert "docxtool.document.exporting" in imports
    assert "docxtool.document.recognition.colon" in imports
