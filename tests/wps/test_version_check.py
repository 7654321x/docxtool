from __future__ import annotations

import logging
import sys

import pytest

from apps.wps import version_check
from apps.wps.public_api import PublicApiError
from apps.wps.version_check import UpdateInfo, check_for_update


class _Api:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error

    def client_version(self):
        if self.error is not None:
            raise self.error
        return self.response


def test_check_for_update_uses_version_ordering_not_string_order(monkeypatch):
    monkeypatch.setattr(version_check, "package_version", lambda: "1.9.0")

    result = check_for_update(
        _Api(
            {
                "latest_version": "1.10.0",
                "download_page": "https://docx.toolpp.cn/download",
            }
        )
    )

    assert result == UpdateInfo(
        current_version="1.9.0",
        latest_version="1.10.0",
        update_available=True,
        download_page="https://docx.toolpp.cn/download",
    )


def test_check_for_update_returns_no_update_for_lower_or_equal_versions(monkeypatch):
    monkeypatch.setattr(version_check, "package_version", lambda: "1.10.0")

    for latest in ("1.9.0", "1.10.0"):
        result = check_for_update(
            _Api(
                {
                    "latest_version": latest,
                    "download_page": "https://docx.toolpp.cn/download",
                }
            )
        )

        assert result is not None
        assert result.update_available is False


def test_check_for_update_logs_invalid_server_responses_but_leaves_transport_to_api_owner(monkeypatch, caplog):
    monkeypatch.setattr(version_check, "package_version", lambda: "5.8.9")

    with caplog.at_level(logging.DEBUG, logger="docx_tool"):
        assert check_for_update(_Api(error=PublicApiError("WPS_PUBLIC_SERVER_UNAVAILABLE", "temporarily unavailable", network=True, degradable=True))) is None
        assert check_for_update(
            _Api({"latest_version": "not-a-version", "download_page": "https://docx.toolpp.cn/download"})
        ) is None
        assert check_for_update(_Api({"latest_version": "5.8.10"})) is None

    failures = [
        record
        for record in caplog.records
        if getattr(record, "wps_event", "") == "launcher.version_check.failed"
        and record.levelno == logging.WARNING
    ]
    assert len(failures) == 2
    assert {record.wps_fields["stage"] for record in failures} == {"server_response"}
    assert all(record.wps_fields["error_type"] in {"InvalidVersion", "ValueError"} for record in failures)
    assert "not-a-version" not in caplog.text
    assert "temporarily unavailable" not in caplog.text


def test_check_for_update_logs_unexpected_api_owner_exceptions(monkeypatch, caplog):
    monkeypatch.setattr(version_check, "package_version", lambda: "5.8.9")

    with caplog.at_level(logging.DEBUG, logger="docx_tool"):
        assert check_for_update(_Api(error=RuntimeError("private response body"))) is None

    failure = next(
        record for record in caplog.records
        if getattr(record, "wps_event", "") == "launcher.version_check.failed"
        and record.levelno == logging.WARNING
    )
    assert failure.wps_fields["stage"] == "request"
    assert failure.wps_fields["error_code"] == "WPS_VERSION_CHECK_FAILED"
    assert failure.wps_fields["error_type"] == "RuntimeError"
    assert "private response body" not in caplog.text


@pytest.mark.skipif(sys.platform != "win32", reason="Windows desktop update dialog")
def test_update_startup_notice_opens_only_the_download_page(monkeypatch):
    from apps.wps.desktop_runtime import _show_startup_notice

    opened = []

    class FakeMessageBox:
        Information = "information"
        RejectRole = "reject"
        AcceptRole = "accept"

        def __init__(self, _icon, _title, message):
            self.message = message
            self.buttons = []
            self.clicked = None

        def addButton(self, text, _role):
            button = object()
            self.buttons.append((text, button))
            return button

        def setDefaultButton(self, _button):
            return None

        def exec_(self):
            self.clicked = self.buttons[-1][1]

        def clickedButton(self):
            return self.clicked

    monkeypatch.setattr("apps.wps.desktop_runtime.QMessageBox", FakeMessageBox)
    monkeypatch.setattr(
        "apps.wps.desktop_runtime.webbrowser.open",
        lambda page: opened.append(page),
    )

    _show_startup_notice(
        UpdateInfo(
            current_version="1.9.0",
            latest_version="1.10.0",
            update_available=True,
            download_page="https://docx.toolpp.cn/download",
        )
    )

    # The fake's last button is the update action, matching the user choice.
    assert opened == ["https://docx.toolpp.cn/download"]
