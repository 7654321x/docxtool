"""Internal Web dispatch must preserve legacy external routing and errors."""

from __future__ import annotations

import pytest

from docxtool.application.document_dispatch import select_web_document_type
from docxtool.application.document_job import DocumentJobContractError


def test_official_default_and_full_config_reach_same_domain():
    assert select_web_document_type("task-1", None, None) == "official"
    assert select_web_document_type(
        "task-2", {"page": {}, "styles": {}}, {"format_mode": "official", "processing_mode": "smart"}
    ) == "official"


def test_paper_template_and_overlay_select_paper_domain():
    assert select_web_document_type(
        "task-3", None, {
            "format_mode": "paper",
            "paper_template_id": "xizheng",
            "paper_format_config": {"heading_rules": []},
        }
    ) == "paper"


def test_missing_paper_template_leaves_error_mapping_to_paper_owner():
    assert select_web_document_type("task-4", None, {"format_mode": "paper"}) == "paper"


def test_unknown_domain_does_not_fall_back_to_official():
    with pytest.raises(DocumentJobContractError, match="JOB_DOCUMENT_TYPE_INVALID"):
        select_web_document_type("task-5", None, {"format_mode": "contract"})
