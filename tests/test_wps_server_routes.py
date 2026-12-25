from collections import OrderedDict
from io import BytesIO
import json
import threading

import pytest

from docxtool.web.rate_limits import auth_rate_allow
from docxtool.web.routing import match_get_route, match_post_route
from docxtool.version import package_version
from docxtool.wps_server import route_handlers
from docxtool.wps_server.route_handlers import handle_wps_action


def test_wps_public_routes_are_explicit():
    assert match_get_route("/wps-api/v1/auth/me").action == "wps_auth_me"
    assert match_get_route("/wps-api/v1/client/version").action == "wps_client_version"
    expected = {
        "/wps-api/v1/auth/register": "wps_auth_register",
        "/wps-api/v1/auth/login": "wps_auth_login",
        "/wps-api/v1/device/identify": "wps_device_identify",
        "/wps-api/v1/device/session": "wps_device_session",
        "/wps-api/v1/auth/logout": "wps_auth_logout",
        "/wps-api/v1/heartbeat": "wps_heartbeat",
        "/wps-api/v1/notifications/read": "wps_notifications_read",
        "/wps-api/v1/format/authorize": "wps_format_authorize",
        "/wps-api/v1/format/result": "wps_format_result",
    }
    assert {path: match_post_route(path).action for path in expected} == expected


def test_wps_client_version_is_public_and_returns_only_update_metadata():
    class Handler:
        headers = {}
        client_address = ("127.0.0.1", 12345)

        def __init__(self):
            self.responses = []

        def _json(self, body, status):
            self.responses.append((status, body))

    handler = Handler()
    handle_wps_action(
        handler,
        "client_version",
        connect_func=lambda: None,
        sql_lock=None,
        format_profile={"config_version": "test-config"},
        now_func=lambda: 1000,
        client_ip_func=lambda *_args: pytest.fail("client version must not resolve client IP"),
        rate_allow=lambda *_args: pytest.fail("client version must not use rate limiting"),
    )

    assert len(handler.responses) == 1
    status, response = handler.responses[0]
    assert status == 200
    assert response["ok"] is True
    assert response["api_version"] == "wps-api-v1"
    assert response["server_time"] == 1000
    assert response["data"] == {
        "latest_version": package_version(),
        "download_page": "https://docx.toolpp.cn/download",
        "release_notes": [],
    }


def test_retired_account_login_never_authenticates_or_consumes_login_rate_limit():
    payload = json.dumps(
        {"username": "User01", "password": "Pass01", "device": {}},
    ).encode("utf-8")

    class Handler:
        headers = {
            "Content-Type": "application/json",
            "Content-Length": str(len(payload)),
        }
        client_address = ("127.0.0.1", 12345)
        rfile = BytesIO(payload)

        def __init__(self):
            self.responses = []

        def _json(self, body, status):
            self.responses.append((status, body))

    calls = []

    def rate_allow(scope, key, window, limit):
        calls.append((scope, key, window, limit))
        return False, 9

    handler = Handler()
    handle_wps_action(
        handler,
        "login",
        connect_func=lambda: None,
        sql_lock=None,
        format_profile={"config_version": "test-config"},
        now_func=lambda: 1000,
        client_ip_func=lambda _headers, _address: "203.0.113.10",
        rate_allow=rate_allow,
    )

    assert calls == []
    assert handler.responses[0][0] == 410
    assert handler.responses[0][1]["error"]["code"] == "WPS_ACCOUNT_MODE_RETIRED"




def test_shared_nat_allows_more_than_120_distinct_machine_labels(monkeypatch):
    calls = []
    monkeypatch.setattr(
        route_handlers, "identify_machine",
        lambda payload, **_kw: calls.append(payload["machine_code"]) or
        {"machine_code": payload["machine_code"], "recorded": True},
    )
    buckets = OrderedDict()
    lock = threading.Lock()

    def rate_allow(scope, key, window, limit):
        return auth_rate_allow(
            scope, key, window, limit, auth_rate_limit=buckets,
            rate_lock=lock, now=1000,
        )

    for index in range(121):
        encoded = json.dumps({
            "machine_code": "DCT-1234-ABCD-5678-%04X" % index,
            "device_name": "NAT PC",
            "platform": "windows", "app_version": "6.0.47",
        }).encode("utf-8")

        class Handler:
            headers = {"Content-Type": "application/json",
                       "Content-Length": str(len(encoded))}
            client_address = ("127.0.0.1", 12345)

            def __init__(self):
                self.rfile = BytesIO(encoded)
                self.responses = []

            def _json(self, body, status):
                self.responses.append((status, body))

        handler = Handler()
        handle_wps_action(
            handler, "device_identify",
            connect_func=lambda: None, sql_lock=None,
            format_profile={"config_version": "test-config"},
            now_func=lambda: 1000,
            client_ip_func=lambda _h, _a: "203.0.113.10",
            rate_allow=rate_allow,
        )
        assert handler.responses[0][0] == 200
    assert len(calls) == 121


def test_machine_identify_rate_limit_rejects_before_registry_write(monkeypatch):
    payload = json.dumps(
        {
            "machine_code": "DCT-1234-ABCD-5678-90EF",
            "device_name": "测试电脑",
            "platform": "windows",
            "app_version": "5.8.9",
        },
    ).encode("utf-8")

    class Handler:
        client_address = ("127.0.0.1", 12345)

        def __init__(self):
            self.headers = {
                "Content-Type": "application/json",
                "Content-Length": str(len(payload)),
            }
            self.rfile = BytesIO(payload)
            self.responses = []

        def _json(self, body, status):
            self.responses.append((status, body))

    service_calls = []

    def identify_machine(request_payload, **_kwargs):
        service_calls.append(request_payload)
        return {"machine_code": request_payload["machine_code"], "recorded": True}

    monkeypatch.setattr(route_handlers, "identify_machine", identify_machine)
    buckets = OrderedDict()
    bucket_lock = threading.Lock()

    def rate_allow(scope, key, window, limit):
        return auth_rate_allow(
            scope,
            key,
            window,
            limit,
            auth_rate_limit=buckets,
            rate_lock=bucket_lock,
            now=1000,
        )

    for _ in range(route_handlers.WPS_MACHINE_IDENTIFY_PER_MACHINE):
        handler = Handler()
        handle_wps_action(
            handler,
            "device_identify",
            connect_func=lambda: None,
            sql_lock=None,
            format_profile={"config_version": "test-config"},
            now_func=lambda: 1000,
            client_ip_func=lambda _headers, _address: "203.0.113.10",
            rate_allow=rate_allow,
        )
        assert handler.responses[0][0] == 200

    rejected = Handler()
    handle_wps_action(
        rejected,
        "device_identify",
        connect_func=lambda: None,
        sql_lock=None,
        format_profile={"config_version": "test-config"},
        now_func=lambda: 1000,
        client_ip_func=lambda _headers, _address: "203.0.113.10",
        rate_allow=rate_allow,
    )

    assert len(service_calls) == route_handlers.WPS_MACHINE_IDENTIFY_PER_MACHINE
    assert rejected.responses[0][0] == 429
    assert rejected.responses[0][1]["error"]["code"] == "RATE_LIMITED"
    assert set(buckets) == {"wps-machine-identify-ip:203.0.113.10",
                            "wps-machine-identify-code:203.0.113.10:DCT-1234-ABCD-5678-90EF"}
