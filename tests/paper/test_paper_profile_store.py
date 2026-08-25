from __future__ import annotations

from pathlib import Path

import pytest

from apps.paper.profile_store import PaperProfileError, PaperProfileStore
from apps.paper.templates import template_mapping


def test_paper_profiles_are_account_scoped_and_system_templates_are_read_only(tmp_path: Path) -> None:
    store = PaperProfileStore(tmp_path / "paper_profiles.db")

    first = store.initialize("user-a")
    assert first["active_profile_id"] == "system:xizheng"
    assert {item["profile_id"] for item in first["profiles"]} >= {
        "system:xizheng",
        "system:science_general",
    }

    created = store.create("user-a", "我的论文模板", template_mapping("xizheng"))
    assert created["is_system"] is False
    assert created["revision"] == 1
    assert store.response("user-b")["active_profile_id"] == "system:xizheng"
    assert created["profile_id"] not in {
        item["profile_id"] for item in store.response("user-b")["profiles"]
    }

    updated = store.update(
        "user-a",
        created["profile_id"],
        "我的论文模板 2",
        created["format_config"],
        expected_revision=created["revision"],
    )
    assert updated["revision"] == 2
    with pytest.raises(PaperProfileError, match="PAPER_PROFILE_REVISION_CONFLICT"):
        store.update(
            "user-a",
            created["profile_id"],
            "过期修改",
            created["format_config"],
            expected_revision=created["revision"],
        )

    with pytest.raises(PaperProfileError, match="PAPER_PROFILE_SYSTEM_LOCKED"):
        store.delete("user-a", "system:xizheng")


def test_paper_profile_rejects_unknown_template_and_invalid_config(tmp_path: Path) -> None:
    store = PaperProfileStore(tmp_path / "paper_profiles.db")
    with pytest.raises(PaperProfileError, match="PAPER_PROFILE_CONFIG_INVALID"):
        store.create("user-a", "无效模板", {"template_id": "missing"})
