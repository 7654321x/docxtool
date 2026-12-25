"""Directory-level Paper Writer migration compatibility checks.

Mechanically relocated helpers must remain exactly the same objects at the
legacy import boundary. These tests do not update any golden output.
"""
from __future__ import annotations

from apps.paper.engine import docx_writer as legacy
from apps.paper.engine.writing import (
    apply_template_toc_styles_to_document, build_toc_format_contract,
)
from apps.paper.engine.writing import constants, measurements, toc_contract, toc_fields, toc_styles
from apps.paper.templates import load_template


def test_writer_directory_and_legacy_entry_export_same_owners():
    assert legacy.build_toc_format_contract is build_toc_format_contract
    assert legacy.build_toc_format_contract is toc_contract.build_toc_format_contract
    assert legacy.apply_template_toc_styles_to_document is apply_template_toc_styles_to_document
    assert legacy.apply_template_toc_styles_to_document is toc_styles.apply_template_toc_styles_to_document
    assert legacy._add_word_toc_field is toc_fields._add_word_toc_field
    assert legacy._append_hidden_tc_field is toc_fields._append_hidden_tc_field
    assert legacy._font_size_pt is measurements._font_size_pt
    assert legacy._line_spacing_spec is measurements._line_spacing_spec
    assert legacy.PPR_ORDER is constants.PPR_ORDER
    assert legacy.TOC_STYLE_BY_ID is constants.TOC_STYLE_BY_ID


def test_resolved_toc_contract_matches_legacy_for_real_templates():
    for template_id in ("science_general", "xizheng"):
        config = load_template(template_id)
        direct = toc_contract.build_toc_format_contract(config)
        compat = legacy.build_toc_format_contract(config)
        assert direct == compat
        assert direct["levels"].keys() == {"1", "2", "3"}


def test_relocated_measurement_owner_keeps_number_and_physical_unit_semantics():
    assert measurements._font_size_pt("三号") == legacy._font_size_pt("三号")
    assert measurements._number("1.5 倍") == 1.5
    assert measurements._spacing_lines("1.5 倍") == 1.5
    assert measurements._spacing_points("12 pt") == 12
    assert measurements._line_spacing_spec("1.5 倍") == (1.5, True)
