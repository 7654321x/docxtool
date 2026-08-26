from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import sqlite3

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
    assert store.response("user-a")["active_profile_id"] == "system:xizheng"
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
    assert store.response("user-a")["active_profile_id"] == "system:xizheng"
    selected = store.select("user-a", created["profile_id"])
    assert selected["active_profile_id"] == created["profile_id"]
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


def test_paper_profile_allows_format_property_overlay(tmp_path: Path) -> None:
    store = PaperProfileStore(tmp_path / "paper_profiles.db")
    config = template_mapping("xizheng")
    config["style_rules"]["正文_段落"]["properties"]["font_size"] = "四号"
    config["style_rules"]["引用段落"]["properties"] = {"font_size": "五号"}

    saved = store.create("user-a", "正文调整", config)

    assert saved["format_config"]["style_rules"]["正文_段落"]["properties"]["font_size"] == "四号"
    assert saved["format_config"]["style_rules"]["引用段落"]["properties"] == {"font_size": "五号"}
    assert saved["format_config"]["style_rules"]["引用段落"]["inherit"] == "正文_段落"
    assert saved["format_config"]["flow_rules"] == template_mapping("xizheng")["flow_rules"]
    assert saved["format_config"]["heading_rules"] == template_mapping("xizheng")["heading_rules"]


@pytest.mark.parametrize("section", ["flow_rules", "heading_rules"])
def test_paper_profile_rejects_structural_rule_changes(tmp_path: Path, section: str) -> None:
    store = PaperProfileStore(tmp_path / "paper_profiles.db")
    config = deepcopy(template_mapping("xizheng"))
    if section == "flow_rules":
        config[section][0]["break_action"] = "无"
    else:
        config[section][0]["pattern"] = ".*"

    with pytest.raises(PaperProfileError, match="PAPER_PROFILE_CONFIG_INVALID"):
        store.create("user-a", "篡改结构", config)


@pytest.mark.parametrize("mutation", ["template_id", "style_module", "style_node"])
def test_paper_profile_rejects_template_contract_changes(tmp_path: Path, mutation: str) -> None:
    store = PaperProfileStore(tmp_path / "paper_profiles.db")
    config = deepcopy(template_mapping("xizheng"))
    if mutation == "template_id":
        config["template_id"] = "science_general"
    elif mutation == "style_module":
        config["style_rules"]["正文_段落"]["module"] = "封面"
    else:
        config["style_rules"]["新增节点"] = deepcopy(config["style_rules"]["正文_段落"])

    with pytest.raises(PaperProfileError, match="PAPER_PROFILE_CONFIG_INVALID"):
        store.create("user-a", "篡改模板契约", config)


def test_paper_profile_accepts_an_unchanged_system_template_copy(tmp_path: Path) -> None:
    store = PaperProfileStore(tmp_path / "paper_profiles.db")

    saved = store.create("user-a", "系统模板副本", template_mapping("science_general"))

    assert saved["template_id"] == "science_general"
    assert saved["format_config"] == template_mapping("science_general")


def test_paper_profile_update_rejects_switching_template_contract(tmp_path: Path) -> None:
    store = PaperProfileStore(tmp_path / "paper_profiles.db")
    saved = store.create("user-a", "固定模板", template_mapping("xizheng"))

    with pytest.raises(PaperProfileError, match="PAPER_PROFILE_CONFIG_INVALID"):
        store.update(
            "user-a",
            saved["profile_id"],
            "换模板",
            template_mapping("science_general"),
            expected_revision=saved["revision"],
        )


def test_paper_profile_does_not_silently_recover_a_tampered_stored_contract(
    tmp_path: Path,
) -> None:
    database = tmp_path / "paper_profiles.db"
    store = PaperProfileStore(database)
    saved = store.create("user-a", "待篡改模板", template_mapping("xizheng"))
    config = deepcopy(saved["format_config"])
    config["style_rules"]["正文_段落"]["module"] = "篡改模块"

    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE paper_profiles SET config_json=? WHERE profile_id=?",
            (json.dumps(config, ensure_ascii=False), saved["profile_id"]),
        )

    with pytest.raises(PaperProfileError, match="PAPER_PROFILE_DATABASE_FAILED"):
        store.get("user-a", saved["profile_id"])


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("global_settings", "page_size"), "B5"),
        (("global_settings", "orientation"), "斜向"),
        (("global_settings", "page_number_font"), ""),
        (("global_settings", "margin_top"), 2),
        (("global_settings", "margin_top"), "2字符"),
        (("global_settings", "margin_bottom"), "2行"),
        (("style_rules", "正文_段落", "properties", "alignment"), "分散对齐"),
        (("style_rules", "正文_段落", "properties", "font_size"), "未知字号"),
        (("style_rules", "正文_段落", "properties", "line_spacing"), "非法行距"),
        (("style_rules", "正文_段落", "properties", "first_line_indent"), "非法长度"),
        (("style_rules", "一级标题", "properties", "outline_level"), 9),
        (("style_rules", "一级标题", "properties", "bold"), "true"),
        (("style_rules", "一级标题", "properties", "numbering_type"), "罗马"),
    ],
)
def test_paper_profile_rejects_unsupported_format_values(
    tmp_path: Path, path: tuple[str, ...], value: object
) -> None:
    store = PaperProfileStore(tmp_path / "paper_profiles.db")
    config = deepcopy(template_mapping("xizheng"))
    target = config
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value

    with pytest.raises(PaperProfileError, match="PAPER_PROFILE_CONFIG_INVALID"):
        store.create("user-a", "非法格式值", config)
