from __future__ import annotations

from copy import deepcopy
import json
import logging
from pathlib import Path
import sqlite3

import pytest

import apps.paper.profile_store as profile_store_module
from apps.paper.profile_store import PROFILE_SCHEMA_VERSION, PaperProfileError, PaperProfileStore
from apps.paper.templates import template_mapping


FIXTURES_DIR = Path(__file__).with_name("fixtures")


def _legacy_template_mapping(template_id: str) -> dict:
    return json.loads(
        (FIXTURES_DIR / f"legacy_{template_id}.json").read_text(encoding="utf-8")
    )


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
        config[section][0]["break_action"] = "分页符"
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


def test_paper_profile_persists_schema_and_template_contract_metadata(tmp_path: Path) -> None:
    database = tmp_path / "paper_profiles.db"
    store = PaperProfileStore(database)
    saved = store.create("user-a", "带版本元数据", template_mapping("xizheng"))

    with sqlite3.connect(database) as connection:
        row = connection.execute(
            """SELECT profile_schema_version, template_version, contract_fingerprint
               FROM paper_profiles WHERE profile_id=?""",
            (saved["profile_id"],),
        ).fetchone()

    assert row is not None
    assert row[0] == PROFILE_SCHEMA_VERSION
    assert row[1] == saved["version"]
    assert isinstance(row[2], str) and len(row[2]) == 64


def test_schema_v2_profile_rebase_preserves_one_based_outline_level_on_template_upgrade(
    tmp_path: Path,
    monkeypatch,
) -> None:
    database = tmp_path / "paper_profiles.db"
    store = PaperProfileStore(database, now_func=lambda: 200)
    config = deepcopy(template_mapping("xizheng"))
    config["style_rules"]["一级标题"]["properties"]["outline_level"] = 1
    saved = store.create("user-a", "可迁移模板", config)

    original_template_mapping = profile_store_module.template_mapping
    future = deepcopy(template_mapping("xizheng"))
    future["version"] = "99.0.0"
    future["style_rules"]["新增只读节点"] = deepcopy(future["style_rules"]["正文_段落"])

    def future_template_mapping(template_id: str) -> dict:
        if template_id == "xizheng":
            return deepcopy(future)
        return original_template_mapping(template_id)

    monkeypatch.setattr(profile_store_module, "template_mapping", future_template_mapping)

    migrated = store.get("user-a", saved["profile_id"])

    assert migrated["revision"] == saved["revision"] + 1
    assert migrated["version"] == "99.0.0"
    assert (
        migrated["format_config"]["style_rules"]["一级标题"]["properties"]["outline_level"]
        == 1
    )
    assert "新增只读节点" in migrated["format_config"]["style_rules"]


def test_science_profile_without_header_rebases_without_losing_user_formats(tmp_path, monkeypatch):
    previous = template_mapping("science_general")
    previous["version"] = "1.1.0"
    del previous["global_settings"]["header"]
    next(step for step in previous["flow_rules"] if step["module"] == "正文").pop("header_rule")
    store = PaperProfileStore(tmp_path / "paper_profiles.db")
    with monkeypatch.context() as old:
        old.setattr(profile_store_module, "template_mapping", lambda _id: deepcopy(previous))
        custom = deepcopy(previous)
        custom["global_settings"]["western_font"] = "Calibri"
        saved = store.create("user-a", "旧版理工", custom)
    migrated = store.get("user-a", saved["profile_id"])
    settings = migrated["format_config"]["global_settings"]
    assert settings["western_font"] == "Calibri"
    assert settings["header"]["enabled"] is False
    assert migrated["revision"] == saved["revision"] + 1
    assert store.get("user-a", saved["profile_id"])["revision"] == migrated["revision"]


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


@pytest.mark.parametrize("template_id", ["xizheng", "science_general"])
def test_legacy_custom_profile_is_migrated_to_current_template_contract(
    tmp_path: Path, template_id: str
) -> None:
    database = tmp_path / "paper_profiles.db"
    store = PaperProfileStore(database, now_func=lambda: 100)
    store.initialize("user-a")
    legacy = _legacy_template_mapping(template_id)
    legacy["global_settings"]["margin_top"] = "2.8cm"
    legacy["style_rules"]["正文_段落"]["properties"]["font"] = "仿宋"
    legacy["style_rules"]["正文_段落"]["properties"]["space_before"] = "1磅"

    with sqlite3.connect(database) as connection:
        connection.execute(
            """INSERT INTO paper_profiles
               (profile_id, owner_user_id, name, name_key, template_id,
                config_json, revision, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "paper_legacy",
                "user-a",
                "旧模板",
                "旧模板",
                template_id,
                json.dumps(legacy, ensure_ascii=False),
                3,
                100,
                100,
            ),
        )
        connection.execute(
            "UPDATE paper_profile_state SET active_profile_id=? WHERE owner_user_id=?",
            ("paper_legacy", "user-a"),
        )

    response = store.response("user-a")
    current = template_mapping(template_id)
    migrated = response["active_profile"]
    assert response["active_profile_id"] == "paper_legacy"
    assert migrated["revision"] == 4
    assert migrated["version"] == current["version"]
    assert migrated["format_config"]["global_settings"]["margin_top"] == "2.8cm"
    assert migrated["format_config"]["style_rules"]["正文_段落"]["properties"]["font"] == "仿宋"
    assert migrated["format_config"]["style_rules"]["正文_段落"]["properties"]["space_before"] == "1磅"
    assert migrated["format_config"]["style_rules"]["一级标题"]["properties"]["outline_level"] == 1
    assert migrated["format_config"]["style_rules"]["二级标题"]["properties"]["outline_level"] == 2
    assert migrated["format_config"]["style_rules"]["三级标题"]["properties"]["outline_level"] == 3
    assert migrated["format_config"]["style_rules"]["四级标题"]["properties"]["outline_level"] == 4
    assert migrated["format_config"]["flow_rules"] == current["flow_rules"]
    assert set(migrated["format_config"]["style_rules"]) == set(current["style_rules"])

    with sqlite3.connect(database) as connection:
        revision, stored_config = connection.execute(
            "SELECT revision, config_json FROM paper_profiles WHERE profile_id=?",
            ("paper_legacy",),
        ).fetchone()
    assert revision == 4
    assert json.loads(stored_config) == migrated["format_config"]

    assert store.get("user-a", "paper_legacy")["revision"] == 4


def test_legacy_profile_migration_allows_new_editable_style_values(tmp_path: Path) -> None:
    database = tmp_path / "paper_profiles.db"
    store = PaperProfileStore(database, now_func=lambda: 100)
    store.initialize("user-a")
    legacy = _legacy_template_mapping("xizheng")
    legacy["style_rules"]["引用段落"]["properties"] = {"font_size": "五号"}

    with sqlite3.connect(database) as connection:
        connection.execute(
            """INSERT INTO paper_profiles
               (profile_id, owner_user_id, name, name_key, template_id,
                config_json, revision, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "paper_legacy_editable",
                "user-a",
                "旧模板可编辑覆盖",
                "旧模板可编辑覆盖",
                "xizheng",
                json.dumps(legacy, ensure_ascii=False),
                3,
                100,
                100,
            ),
        )
        connection.execute(
            "UPDATE paper_profile_state SET active_profile_id=? WHERE owner_user_id=?",
            ("paper_legacy_editable", "user-a"),
        )

    migrated = store.response("user-a")["active_profile"]

    assert migrated["revision"] == 4
    assert (
        migrated["format_config"]["style_rules"]["引用段落"]["properties"]["font_size"]
        == "五号"
    )


def test_legacy_profile_migration_rejects_immutable_contract_tampering(
    tmp_path: Path, caplog,
) -> None:
    database = tmp_path / "paper_profiles.db"
    store = PaperProfileStore(database)
    store.initialize("user-a")
    legacy = _legacy_template_mapping("xizheng")
    legacy["flow_rules"][0]["module"] = "篡改模块"

    with sqlite3.connect(database) as connection:
        connection.execute(
            """INSERT INTO paper_profiles
               (profile_id, owner_user_id, name, name_key, template_id,
                config_json, revision, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "paper_legacy_tampered",
                "user-a",
                "旧模板篡改",
                "旧模板篡改",
                "xizheng",
                json.dumps(legacy, ensure_ascii=False),
                3,
                100,
                100,
            ),
        )
        connection.execute(
            "UPDATE paper_profile_state SET active_profile_id=? WHERE owner_user_id=?",
            ("paper_legacy_tampered", "user-a"),
        )

    with caplog.at_level(logging.DEBUG, logger="docx_tool.paper"):
        with pytest.raises(PaperProfileError, match="PAPER_PROFILE_DATABASE_FAILED"):
            store.response("user-a")

    failures = [
        record for record in caplog.records
        if getattr(record, "paper_event", {}).get("event") == "paper.profile.legacy_migration.failed"
    ]
    assert failures
    assert "篡改模块" not in caplog.text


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
        (("style_rules", "一级标题", "properties", "outline_level"), 10),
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


@pytest.mark.parametrize("level", [None, 1, 9])
def test_paper_profile_accepts_one_based_outline_levels(tmp_path: Path, level: int | None) -> None:
    store = PaperProfileStore(tmp_path / "paper_profiles.db")
    config = deepcopy(template_mapping("xizheng"))
    config["style_rules"]["一级标题"]["properties"]["outline_level"] = level

    saved = store.create("user-a", f"{level}级模板", config)

    assert saved["format_config"]["style_rules"]["一级标题"]["properties"]["outline_level"] == level


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("orientation", []),
        ("alignment", {}),
        ("font_size", []),
        ("numbering_type", {}),
        ("leader", []),
    ],
)
def test_paper_profile_rejects_unhashable_enum_values(key: str, value: object) -> None:
    with pytest.raises(PaperProfileError, match="PAPER_PROFILE_CONFIG_INVALID"):
        profile_store_module._validate_editable_value(key, value)


def test_linux_paper_profile_database_uses_xdg_state_home(tmp_path: Path) -> None:
    root = profile_store_module._xdg_state_root(str(tmp_path / "state"), tmp_path)
    assert root / "DocxTool" / "paper" / "paper_profiles.db" == (
        tmp_path / "state" / "DocxTool" / "paper" / "paper_profiles.db"
    )


def test_linux_paper_profile_database_uses_standard_fallback_for_relative_xdg(tmp_path: Path) -> None:
    root = profile_store_module._xdg_state_root("relative-state", tmp_path)
    assert root / "DocxTool" / "paper" / "paper_profiles.db" == (
        tmp_path / ".local" / "state" / "DocxTool" / "paper" / "paper_profiles.db"
    )


def test_current_profile_does_not_silently_migrate_zero_based_outline_level(tmp_path: Path, caplog) -> None:
    database = tmp_path / "paper_profiles.db"
    store = PaperProfileStore(database)
    saved = store.create("user-a", "当前模板", template_mapping("xizheng"))
    config = deepcopy(saved["format_config"])
    config["style_rules"]["一级标题"]["properties"]["outline_level"] = 0

    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE paper_profiles SET config_json=? WHERE profile_id=?",
            (json.dumps(config, ensure_ascii=False), saved["profile_id"]),
        )

    with caplog.at_level(logging.DEBUG, logger="docx_tool.paper"):
        with pytest.raises(PaperProfileError, match="PAPER_PROFILE_DATABASE_FAILED"):
            store.get("user-a", saved["profile_id"])

    assert any(
        getattr(record, "paper_event", {}).get("event")
        == "paper.profile.record.validation.failed.diagnostic"
        for record in caplog.records
    )


def test_newer_paper_profile_schema_is_logged_and_left_unchanged(tmp_path: Path, caplog) -> None:
    database = tmp_path / "paper_profiles.db"
    store = PaperProfileStore(database)
    saved = store.create("user-a", "较新版本", template_mapping("xizheng"))

    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE paper_profiles SET profile_schema_version=? WHERE profile_id=?",
            (PROFILE_SCHEMA_VERSION + 1, saved["profile_id"]),
        )

    with caplog.at_level(logging.DEBUG, logger="docx_tool.paper"):
        with pytest.raises(PaperProfileError, match="PAPER_PROFILE_DATABASE_FAILED"):
            store.get("user-a", saved["profile_id"])

    assert any(
        getattr(record, "paper_event", {}).get("event") == "paper.profile.schema.unsupported"
        for record in caplog.records
    )
    with sqlite3.connect(database) as connection:
        stored_version = connection.execute(
            "SELECT profile_schema_version FROM paper_profiles WHERE profile_id=?",
            (saved["profile_id"],),
        ).fetchone()[0]
    assert stored_version == PROFILE_SCHEMA_VERSION + 1
