from copy import deepcopy
import http.client
import json
import logging
import sqlite3
import threading

import pytest

from apps.wps.format_profile_store import FormatProfileError, FormatProfileStore
from apps.wps.control.server import WpsControlApplication, create_server
from docxtool.wps_server.format_config import load_active_format_profile


def _config() -> dict:
    return deepcopy(load_active_format_profile()["format_config"])


def test_system_default_profile_makes_heading3_bold():
    styles = load_active_format_profile()["format_config"]["styles"]
    heading3 = next(style for style in styles if style["name"] == "三级标题")

    assert heading3["bold"] is True


def test_system_default_profile_makes_front_date_bold_kaiti_gb2312():
    styles = load_active_format_profile()["format_config"]["styles"]
    date_line = next(style for style in styles if style["name"] == "日期行")

    assert date_line["font"] == "楷体_GB2312"
    assert date_line["bold"] is True


def test_profiles_are_isolated_by_account_and_restore_after_relogin(tmp_path):
    store = FormatProfileStore(tmp_path / "format_profiles.db")
    first = store.create("wusr_a", "机关模板", _config())
    second = store.create("wusr_b", "机关模板", _config())

    assert [item["profile_id"] for item in store.list_profiles("wusr_a")] == [
        first["profile_id"]
    ]
    assert [item["profile_id"] for item in store.list_profiles("wusr_b")] == [
        second["profile_id"]
    ]
    assert store.active_profile("wusr_a")["profile_id"] == first["profile_id"]

    reopened = FormatProfileStore(tmp_path / "format_profiles.db")
    assert reopened.active_profile("wusr_a")["name"] == "机关模板"


def test_profile_name_and_content_can_be_updated_atomically(tmp_path):
    store = FormatProfileStore(tmp_path / "format_profiles.db")
    created = store.create("wusr_a", "旧名称", _config())
    updated_config = _config()
    updated_config["page"]["margin_left_cm"] = 3.2

    updated = store.update(
        "wusr_a", created["profile_id"], "新名称", updated_config
    )

    assert updated["name"] == "新名称"
    assert updated["revision"] == 2
    assert updated["format_config"]["page"]["margin_left_cm"] == 3.2
    assert store.active_profile("wusr_a")["profile_id"] == created["profile_id"]


def test_duplicate_name_is_rejected_without_overwriting_existing_profile(tmp_path):
    store = FormatProfileStore(tmp_path / "format_profiles.db")
    first = store.create("wusr_a", "模板 A", _config())
    second = store.create("wusr_a", "模板 B", _config())

    with pytest.raises(FormatProfileError, match="WPS_FORMAT_PROFILE_NAME_CONFLICT"):
        store.update("wusr_a", second["profile_id"], "模板   A", _config())

    assert store.get("wusr_a", first["profile_id"])["name"] == "模板 A"
    assert store.get("wusr_a", second["profile_id"])["name"] == "模板 B"


def test_deleting_active_profile_switches_to_system_default(tmp_path):
    store = FormatProfileStore(tmp_path / "format_profiles.db")
    created = store.create("wusr_a", "待删除", _config())

    result = store.delete("wusr_a", created["profile_id"])

    assert result == {"deleted": True, "active_profile_id": ""}
    assert store.active_profile("wusr_a") is None


def test_legacy_config_is_imported_once_for_the_first_account(tmp_path):
    store = FormatProfileStore(tmp_path / "format_profiles.db")
    legacy = _config()
    legacy["page"]["margin_right_cm"] = 3.1

    first = store.initialize("wusr_a", legacy)
    second = store.initialize("wusr_a", _config())

    assert first["legacy_imported"] is True
    assert first["active_profile"]["name"] == "我的格式"
    assert first["active_profile"]["format_config"]["page"]["margin_right_cm"] == 3.1
    assert second["legacy_imported"] is False
    assert len(store.list_profiles("wusr_a")) == 1


def test_machine_local_format_profiles_survive_reopening_store(tmp_path):
    path = tmp_path / "format_profiles.db"
    store = FormatProfileStore(path)
    owner = "machine:DCT-AAAA-BBBB-CCCC-DDDD"
    created = store.create(owner, "保留模板", _config())
    reopened = FormatProfileStore(path)
    assert reopened.get(owner, created["profile_id"])["name"] == "保留模板"


def test_invalid_names_and_cross_account_profile_ids_fail(tmp_path):
    store = FormatProfileStore(tmp_path / "format_profiles.db")
    created = store.create("wusr_a", "模板", _config())

    with pytest.raises(FormatProfileError, match="WPS_FORMAT_PROFILE_NAME_REQUIRED"):
        store.create("wusr_a", "  ", _config())
    with pytest.raises(FormatProfileError, match="WPS_FORMAT_PROFILE_NOT_FOUND"):
        store.get("wusr_b", created["profile_id"])


class _MachineRuntime:
    def __init__(self, user_id: str) -> None:
        self.user_id = user_id

    def profile_owner(self) -> str:
        return self.user_id


def test_control_application_binds_profile_owner_to_machine_runtime(tmp_path):
    store = FormatProfileStore(tmp_path / "format_profiles.db")
    first = WpsControlApplication(
        tmp_path, "token", _MachineRuntime("wusr_a"), format_profile_store=store
    )
    second = WpsControlApplication(
        tmp_path, "token", _MachineRuntime("wusr_b"), format_profile_store=store
    )

    created = first.format_profiles_create(
        {"name": "账号甲模板", "format_config": _config()}
    )["saved_profile"]

    assert first.format_profiles_active()["active_profile_id"] == created["profile_id"]
    assert second.format_profiles_active()["active_profile_id"] == "system:default"
    with pytest.raises(FormatProfileError, match="WPS_FORMAT_PROFILE_NOT_FOUND"):
        second.format_profiles_detail(created["profile_id"])


def test_control_application_protects_system_profile_and_requires_account(tmp_path):
    store = FormatProfileStore(tmp_path / "format_profiles.db")
    signed_in = WpsControlApplication(
        tmp_path, "token", _MachineRuntime("wusr_a"), format_profile_store=store
    )
    missing = WpsControlApplication(
        tmp_path, "token", format_profile_store=store
    )

    with pytest.raises(FormatProfileError, match="WPS_FORMAT_PROFILE_SYSTEM_LOCKED"):
        signed_in.format_profiles_delete({"profile_id": "system:default"})
    with pytest.raises(FormatProfileError, match="WPS_MACHINE_RUNTIME_REQUIRED"):
        missing.format_profiles_list()


def test_system_profile_full_override_is_account_scoped_persistent_and_restores_builtin(tmp_path):
    store = FormatProfileStore(tmp_path / "format_profiles.db")
    first = WpsControlApplication(
        tmp_path, "token", _MachineRuntime("wusr_a"), format_profile_store=store
    )
    second = WpsControlApplication(
        tmp_path, "token", _MachineRuntime("wusr_b"), format_profile_store=store
    )
    edited = _config()
    edited["page"]["margin_left_cm"] = 3.2
    edited["punctuation"]["enabled"] = False

    saved = first.format_profiles_update(
        {
            "profile_id": "system:default",
            "name": "系统默认",
            "format_config": edited,
        }
    )
    assert saved["active_profile_id"] == "system:default"
    assert saved["saved_profile"]["is_system"] is True
    assert saved["saved_profile"]["revision"] == 1
    assert saved["active_profile"]["format_config"]["page"]["margin_left_cm"] == 3.2
    assert saved["active_profile"]["format_config"]["punctuation"]["enabled"] is False
    assert second.format_profiles_active()["active_profile"]["format_config"]["page"]["margin_left_cm"] == _config()["page"]["margin_left_cm"]

    reopened = WpsControlApplication(
        tmp_path, "token", _MachineRuntime("wusr_a"),
        format_profile_store=FormatProfileStore(tmp_path / "format_profiles.db"),
    )
    upgraded_default = _config()
    upgraded_default["page"]["margin_left_cm"] = 3.4
    reopened.default_format_config = lambda: {
        "config_version": "next",
        "format_config": upgraded_default,
    }
    persisted = reopened.format_profiles_active()["active_profile"]
    assert persisted["format_config"]["page"]["margin_left_cm"] == 3.2
    assert persisted["revision"] == 1

    reset = reopened.format_system_reset({})
    assert reset["profile"]["format_config"]["page"]["margin_left_cm"] == 3.4
    assert reset["profile"]["revision"] == 0
    assert reopened.format_profile_store.system_override("wusr_a") is None


def test_system_letterhead_is_account_scoped_and_tracks_current_default(tmp_path):
    store = FormatProfileStore(tmp_path / "format_profiles.db")
    first = WpsControlApplication(
        tmp_path, "token", _MachineRuntime("wusr_a"), format_profile_store=store
    )
    second = WpsControlApplication(
        tmp_path, "token", _MachineRuntime("wusr_b"), format_profile_store=store
    )
    letterhead = _config()["letterhead"]
    letterhead["enabled"] = True
    letterhead["agencies"][0]["name"] = "甲机关"
    letterhead["document_number"] = {"agency_code": "甲", "year": 2026, "sequence": 1}
    saved = first.format_system_letterhead_save({"letterhead": letterhead})

    assert saved["active_profile_id"] == "system:default"
    assert saved["active_profile"]["format_config"]["letterhead"]["agencies"][0]["name"] == "甲机关"
    assert first.format_profiles_detail("system:default")["profile"]["format_config"]["letterhead"]["enabled"] is True
    assert second.format_profiles_list()["profiles"][0]["format_config"]["letterhead"]["enabled"] is False
    custom = first.format_profiles_create({"name": "独立模板", "format_config": _config()})
    assert custom["active_profile"]["format_config"]["letterhead"]["agencies"][0]["name"] == ""
    selected = first.format_profiles_select({"profile_id": "system:default"})
    assert selected["active_profile"]["format_config"]["letterhead"]["agencies"][0]["name"] == "甲机关"
    reopened = WpsControlApplication(
        tmp_path, "token", _MachineRuntime("wusr_a"),
        format_profile_store=FormatProfileStore(tmp_path / "format_profiles.db"),
    )
    updated_default = _config()
    updated_default["page"]["margin_left_cm"] = 3.1
    reopened.default_format_config = lambda: {"config_version": "next", "format_config": updated_default}
    merged = reopened.format_profiles_active()["active_profile"]["format_config"]
    assert merged["page"]["margin_left_cm"] == 3.1
    assert merged["letterhead"]["agencies"][0]["name"] == "甲机关"
    assert updated_default["letterhead"]["enabled"] is False


def test_system_letterhead_reset_is_immediate_idempotent_and_preserves_custom_selection(tmp_path):
    store = FormatProfileStore(tmp_path / "format_profiles.db")
    app = WpsControlApplication(
        tmp_path, "token", _MachineRuntime("wusr_a"), format_profile_store=store
    )
    letterhead = _config()["letterhead"]
    letterhead["agencies"][0]["name"] = "已保存的机关"
    app.format_system_letterhead_save({"letterhead": letterhead})
    custom = app.format_profiles_create({"name": "用户模板", "format_config": _config()})
    for _ in range(2):
        reset = app.format_system_letterhead_reset({})
        assert reset["profile"]["format_config"]["letterhead"]["agencies"][0]["name"] == ""
        assert app.format_profiles_active()["active_profile_id"] == custom["active_profile_id"]
    assert app.format_profiles_detail("system:default")["profile"]["format_config"]["letterhead"]["enabled"] is False


def test_legacy_letterhead_reset_preserves_full_system_override(tmp_path):
    app = WpsControlApplication(
        tmp_path, "token", _MachineRuntime("wusr_a"),
        format_profile_store=FormatProfileStore(tmp_path / "format_profiles.db"),
    )
    edited = _config()
    edited["page"]["margin_left_cm"] = 3.2
    edited["letterhead"]["enabled"] = True
    edited["letterhead"]["agencies"][0]["name"] = "覆盖机关"
    edited["letterhead"]["document_number"].update(
        {"agency_code": "东兴", "year": 2026, "sequence": 1}
    )
    app.format_profiles_update(
        {"profile_id": "system:default", "name": "系统默认", "format_config": edited}
    )

    reset = app.format_system_letterhead_reset({})
    assert reset["profile"]["format_config"]["page"]["margin_left_cm"] == 3.2
    assert reset["profile"]["format_config"]["letterhead"]["enabled"] is False
    assert app.format_profile_store.system_override("wusr_a") is not None


def test_system_letterhead_rejects_invalid_content_and_client_owner(tmp_path):
    app = WpsControlApplication(
        tmp_path, "token", _MachineRuntime("wusr_a"),
        format_profile_store=FormatProfileStore(tmp_path / "format_profiles.db"),
    )
    for body in ({"letterhead": None}, {"letterhead": _config()["letterhead"], "owner_user_id": "wusr_b"}):
        with pytest.raises(FormatProfileError, match="WPS_FORMAT_PROFILE_CONFIG_INVALID"):
            app.format_system_letterhead_save(body)
    with pytest.raises(FormatProfileError, match="WPS_FORMAT_PROFILE_CONFIG_INVALID"):
        app.format_system_letterhead_reset({"owner_user_id": "wusr_b"})
    assert app.format_profiles_active()["active_profile_id"] == "system:default"


def test_control_http_routes_create_and_read_local_profiles(tmp_path):
    store = FormatProfileStore(tmp_path / "format_profiles.db")
    server = create_server(
        tmp_path,
        "token",
        0,
        machine_runtime=_MachineRuntime("wusr_a"),
        format_profile_store=store,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1])
    headers = {"Authorization": "Bearer token", "Content-Type": "application/json"}
    try:
        connection.request(
            "POST",
            "/v1/format/profiles/create",
            body=json.dumps({"name": "本机模板", "format_config": _config()}),
            headers=headers,
        )
        created = json.loads(connection.getresponse().read())
        assert created["ok"] is True
        assert created["data"]["saved_profile"]["name"] == "本机模板"

        connection.request("GET", "/v1/format/profiles/active", headers=headers)
        active = json.loads(connection.getresponse().read())
        assert active["ok"] is True
        assert active["data"]["active_profile"]["name"] == "本机模板"

        letterhead = _config()["letterhead"]
        letterhead["agencies"][0]["name"] = "本机机关"
        connection.request(
            "POST", "/v1/format/profiles/system-letterhead/save",
            body=json.dumps({"letterhead": letterhead}), headers=headers,
        )
        saved = json.loads(connection.getresponse().read())
        assert saved["ok"] is True
        assert saved["data"]["active_profile_id"] == "system:default"
        assert saved["data"]["active_profile"]["format_config"]["letterhead"]["agencies"][0]["name"] == "本机机关"
        connection.request(
            "POST", "/v1/format/profiles/system-letterhead/reset",
            body="{}", headers=headers,
        )
        reset = json.loads(connection.getresponse().read())
        assert reset["ok"] is True
        assert reset["data"]["profile"]["format_config"]["letterhead"]["agencies"][0]["name"] == ""

        system_config = _config()
        system_config["page"]["margin_left_cm"] = 3.25
        connection.request(
            "POST", "/v1/format/profiles/update",
            body=json.dumps({
                "profile_id": "system:default",
                "name": "系统默认",
                "format_config": system_config,
            }),
            headers=headers,
        )
        system_saved = json.loads(connection.getresponse().read())
        assert system_saved["ok"] is True
        assert system_saved["data"]["active_profile"]["format_config"]["page"]["margin_left_cm"] == 3.25
        connection.request(
            "POST", "/v1/format/profiles/system/reset",
            body="{}", headers=headers,
        )
        system_reset = json.loads(connection.getresponse().read())
        assert system_reset["ok"] is True
        assert system_reset["data"]["profile"]["format_config"]["page"]["margin_left_cm"] == _config()["page"]["margin_left_cm"]

        connection.request(
            "POST", "/v1/format/profiles/system-letterhead/save",
            body=json.dumps({"letterhead": letterhead}),
            headers={"Authorization": "Bearer invalid", "Content-Type": "application/json"},
        )
        unauthorized = connection.getresponse()
        assert unauthorized.status == 401
        assert json.loads(unauthorized.read())["ok"] is False
    finally:
        connection.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_corrupt_profile_record_logs_safe_decode_diagnostic(tmp_path, caplog):
    database = tmp_path / "format_profiles.db"
    store = FormatProfileStore(database)
    created = store.create("wusr_a", "已保存模板", _config())

    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE format_profiles SET config_json=? WHERE profile_id=?",
            ("{private-profile-data", created["profile_id"]),
        )

    with caplog.at_level(logging.DEBUG, logger="docx_tool"):
        with pytest.raises(FormatProfileError, match="WPS_FORMAT_PROFILE_DATABASE_FAILED"):
            store.get("wusr_a", created["profile_id"])

    diagnostic = next(
        record for record in caplog.records
        if getattr(record, "wps_event", "") == "format_profile.record.decode.failed.diagnostic"
    )
    assert diagnostic.wps_fields["stage"] == "profile_config_readback"
    assert diagnostic.wps_fields["error_type"] == "JSONDecodeError"
    assert "private-profile-data" not in caplog.text


def test_corrupt_system_letterhead_logs_safe_decode_diagnostic(tmp_path, caplog):
    database = tmp_path / "format_profiles.db"
    store = FormatProfileStore(database)
    config = _config()
    store.save_system_letterhead("wusr_a", config["letterhead"], config)

    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE format_system_letterhead SET letterhead_json=? WHERE owner_user_id=?",
            ("{private-letterhead-data", "wusr_a"),
        )

    with caplog.at_level(logging.DEBUG, logger="docx_tool"):
        with pytest.raises(FormatProfileError, match="WPS_FORMAT_PROFILE_DATABASE_FAILED"):
            store.system_letterhead("wusr_a")

    diagnostic = next(
        record for record in caplog.records
        if getattr(record, "wps_event", "") == "format_profile.record.decode.failed.diagnostic"
    )
    assert diagnostic.wps_fields["stage"] == "system_letterhead_readback"
    assert "private-letterhead-data" not in caplog.text


def test_corrupt_system_override_logs_safe_decode_diagnostic(tmp_path, caplog):
    database = tmp_path / "format_profiles.db"
    store = FormatProfileStore(database)
    store.save_system_override("wusr_a", _config())

    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE format_system_override SET config_json=? WHERE owner_user_id=?",
            ("{private-override-data", "wusr_a"),
        )

    with caplog.at_level(logging.DEBUG, logger="docx_tool"):
        with pytest.raises(FormatProfileError, match="WPS_FORMAT_PROFILE_DATABASE_FAILED"):
            store.system_override("wusr_a")

    diagnostic = next(
        record for record in caplog.records
        if getattr(record, "wps_event", "") == "format_profile.record.decode.failed.diagnostic"
    )
    assert diagnostic.wps_fields["stage"] == "system_override_readback"
    assert "private-override-data" not in caplog.text


@pytest.mark.parametrize("custom_profile", [False, True])
def test_requested_defaults_for_official_background_use_saved_active_profile(tmp_path, custom_profile):
    class Runtime(_MachineRuntime):
        def prepare_local_format(self, request_id, command="apply"):
            return {"allowed": True, "request_id": request_id, "command": command, **load_active_format_profile()}

    app = WpsControlApplication(
        tmp_path, "token", Runtime("machine:settings"),
        format_profile_store=FormatProfileStore(tmp_path / "format_profiles.db"),
    )
    config = _config()
    config["page"]["margin_left_cm"] = 3.45
    config["styles"][5]["left_indent"] = 0
    config["numbering"]["enabled"] = False
    if custom_profile:
        app.format_profiles_create({"name": "活动模板", "format_config": config})
    else:
        app.format_profiles_update({"profile_id": "system:default", "format_config": config})
    frozen = app._prepare_local_apply("background-without-payload")
    assert frozen["config_source"] == "active_profile"
    assert frozen["format_config"]["page"]["margin_left_cm"] == 3.45
    assert frozen["format_config"]["styles"][5]["left_indent"] == 0
    assert frozen["format_config"]["numbering"]["enabled"] is False
    assert app._prepare_local_apply("paper", command="paper_apply")["format_config"] != frozen["format_config"]
    app.format_system_reset({})
    assert frozen["format_config"]["page"]["margin_left_cm"] == 3.45


def test_wps_global_spacing_is_resolved_only_for_opt_in_rows_and_keeps_saved_values(tmp_path):
    from docxtool.wps_server.format_config import execution_profile

    config = _config()
    config["page"].update(space_before_line=3, space_after_line=1.5)
    config["styles"][5].pop("spacing_before")
    config["styles"][5].update(
        spacing_before_follow_global=True, spacing_after=0,
        spacing_after_follow_global=False,
    )
    config["styles"][1].update(spacing_before=0, spacing_after_follow_global=True)
    store = FormatProfileStore(tmp_path / "format_profiles.db")
    profile = store.create("machine:test", "Inherit spacing", config)
    stored = store.get("machine:test", profile["profile_id"])["format_config"]
    used = execution_profile(stored)
    assert "spacing_before" not in stored["styles"][5]
    assert used["styles"][5]["spacing_before"] == 3
    assert used["styles"][5]["spacing_after"] == 0
    assert used["styles"][1]["spacing_before"] == 0
    assert used["styles"][1]["spacing_after"] == 1.5
