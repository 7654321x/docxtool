"""Machine identification replaces account/device-secret startup for WPS."""
from __future__ import annotations

import pytest
from io import BytesIO
from urllib.error import HTTPError

from apps.wps import machine_identity
from apps.wps.machine_identity_runtime import MachineIdentityRuntime
from apps.wps.public_api import PublicApiError
from apps.wps.public_api import WpsPublicApi
from apps.wps import public_api
from docxtool.document.configuration.validation import validate_format_config

MACHINE = "DCT-1234-ABCD-5678-90EF"


def test_gateway_502_allows_startup_but_does_not_allow_relay(monkeypatch):
    monkeypatch.setattr(machine_identity, "get_machine_code", lambda **_kwargs: MACHINE)

    def gateway_unavailable(*_args, **_kwargs):
        body = BytesIO(b'{"code":"PROXY_WORKER_ERROR","error":"Worker proxy failed"}')
        raise HTTPError("http://127.0.0.1", 502, "Bad Gateway", {}, body)

    monkeypatch.setattr(public_api, "urlopen", gateway_unavailable)
    api = WpsPublicApi("http://127.0.0.1:9527")
    assert machine_identity.identify_machine(api) == {"machine_code": MACHINE, "recorded": False}
    with pytest.raises(PublicApiError) as exc:
        api.relay_recognition({})
    assert exc.value.status == 502


@pytest.mark.parametrize(
    "status,network,degraded",
    [(0, True, True), (429, False, True), (500, False, True),
     (503, False, True), (400, False, False), (401, False, False),
     (403, False, False), (410, False, False)],
)
def test_machine_identify_temporary_errors_do_not_block_local_work(
    monkeypatch, status, network, degraded,
):
    monkeypatch.setattr(machine_identity, "get_machine_code", lambda **_kwargs: MACHINE)

    class Api:
        def identify_machine(self, _body):
            raise PublicApiError("WPS_REGISTRATION_REJECTED", "server failed",
                                 status, network=network, degradable=degraded)

    if degraded:
        account = machine_identity.identify_machine(Api())
        assert account == {"machine_code": MACHINE, "recorded": False}
        runtime = MachineIdentityRuntime(account)
        assert runtime.summary()["local_apply_available"] is True
        assert runtime.summary()["registration_status"] == "pending"
        assert runtime.prepare_local_format("local-req")["allowed"] is True
    else:
        with pytest.raises(PublicApiError, match="WPS_REGISTRATION_REJECTED"):
            machine_identity.identify_machine(Api())


def test_machine_runtime_retries_after_temporary_failure_without_auth(monkeypatch):
    monkeypatch.setattr(machine_identity, "get_machine_code", lambda **_kwargs: MACHINE)
    called = []

    class Api:
        def identify_machine(self, body):
            called.append(body)
            return {"machine_code": MACHINE, "recorded": True}

    runtime = MachineIdentityRuntime({"machine_code": MACHINE, "recorded": False}, Api())
    # Avoid real-time waits in the deterministic worker regression.
    monkeypatch.setattr(runtime._stop, "wait", lambda _delay: False)
    runtime.start()
    runtime._thread.join(timeout=2)
    assert not runtime._thread.is_alive()
    assert len(called) == 1
    assert runtime.summary()["registration_status"] == "recorded"
    runtime.stop()


def test_machine_runtime_stops_retrying_after_protocol_error(monkeypatch, caplog):
    monkeypatch.setattr(machine_identity, "get_machine_code", lambda **_kwargs: MACHINE)
    called = []

    class Api:
        def identify_machine(self, body):
            called.append(body)
            raise PublicApiError("WPS_FIELD_REQUIRED", "bad request", 400)

    runtime = MachineIdentityRuntime({"machine_code": MACHINE, "recorded": False}, Api())
    monkeypatch.setattr(runtime._stop, "wait", lambda _delay: False)
    import logging
    with caplog.at_level(logging.DEBUG, logger="docx_tool"):
        runtime._retry_registration()
    diagnostic = next(
        record for record in caplog.records
        if getattr(record, "wps_event", "") == "launcher.machine.identify.retry.failed.diagnostic"
    )
    assert diagnostic.wps_fields["exception_chain"] == "PublicApiError"
    assert "bad request" not in caplog.text
    assert len(called) == 1
    assert runtime.summary()["local_apply_available"] is True
    assert runtime.summary()["registration_status"] == "pending"


def test_machine_bootstrap_sends_only_public_metadata(monkeypatch):
    monkeypatch.setattr(machine_identity, "get_machine_code", lambda **_kwargs: MACHINE)

    class Api:
        def identify_machine(self, body):
            assert set(body) == {"machine_code", "device_name", "platform", "app_version"}
            assert body["machine_code"] == MACHINE
            return {"machine_code": MACHINE, "recorded": True}

        def create_machine_identity(self, _body):
            pytest.fail("machine-only client must not generate secret or request bearer")

    result = machine_identity.identify_machine(Api(), device_name="Test PC")
    assert result == {"machine_code": MACHINE, "recorded": True}
    assert set(result) == {"machine_code", "recorded"}


def test_machine_bootstrap_refuses_private_server_fields(monkeypatch):
    monkeypatch.setattr(machine_identity, "get_machine_code", lambda **_kwargs: MACHINE)

    class Api:
        def identify_machine(self, _body):
            return {"machine_code": MACHINE, "recorded": True, "session_token": "forbidden"}

    with pytest.raises(RuntimeError, match="WPS_MACHINE_IDENTIFY_PRIVATE_DATA"):
        machine_identity.identify_machine(Api())


def test_local_machine_runtime_formats_without_bearer_or_remote_owner(monkeypatch):
    runtime = MachineIdentityRuntime({"machine_code": MACHINE, "recorded": True})
    state = runtime.summary()
    assert state == {
        "machine_code": MACHINE,
        "registration_status": "recorded",
        "local_apply_available": True,
    }
    assert runtime.profile_owner() == "machine:" + MACHINE
    assert runtime.prepare_local_format("req-1")["allowed"] is True
    config = runtime.prepare_local_format("req-2")["format_config"]
    validate_format_config(config)
    for retired_method in ("authorize_format", "ensure_session",
                           "acknowledge_notifications", "reload_account"):
        assert not hasattr(runtime, retired_method)
    with pytest.raises(RuntimeError, match="WPS_MACHINE_IDENTITY_CHANGED"):
        runtime.refresh_registration({"machine_code": "DCT-9999-9999-9999-9999"})
