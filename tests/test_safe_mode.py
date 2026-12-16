"""Modo seguro por conexão (ADR-008)."""

from __future__ import annotations

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, ServerVersion, parse_postgres_version

FORM = {
    "name": "PG",
    "engine": "postgresql",
    "host": "localhost",
    "port": 5432,
    "username": "u",
    "database": "shop",
}


class Probe:
    def __init__(self) -> None:
        self.calls: list[ConnectionParams] = []

    def __call__(self, params: ConnectionParams) -> ServerVersion:
        self.calls.append(params)
        return parse_postgres_version(170012)


@pytest.fixture
def probe(monkeypatch: pytest.MonkeyPatch) -> Probe:
    fake = Probe()
    monkeypatch.setattr("dbcheckup.bridge.commands.probe", fake)
    return fake


def create(api: BridgeApi) -> int:
    cid: int = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    return cid


def test_new_connection_starts_with_safe_mode_on() -> None:
    api = BridgeApi()
    cid = create(api)
    assert api.call("connections.get", {"id": cid})["result"]["safe_mode"] is True


def test_params_are_read_only_by_default() -> None:
    assert ConnectionParams("postgresql", "h", 1, "u").read_only is True


def test_turning_off_needs_confirmation_and_is_saved() -> None:
    api = BridgeApi()
    cid = create(api)
    refused = api.call("connections.set_safe_mode", {"id": cid, "enabled": False})
    assert refused["error"]["code"] == "confirmation_required"
    assert api.call("connections.get", {"id": cid})["result"]["safe_mode"] is True
    off = api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    assert off["result"]["safe_mode"] is False
    # vale depois de reabrir o app (fica no SQLite)
    assert BridgeApi().call("connections.list", {})["result"][0]["safe_mode"] is False
    on = api.call("connections.set_safe_mode", {"id": cid, "enabled": True})
    assert on["result"]["safe_mode"] is True


def test_editing_the_connection_keeps_safe_mode() -> None:
    api = BridgeApi()
    cid = create(api)
    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    api.call("connections.update", {"id": cid, "connection": {**FORM, "name": "Outro"}})
    assert api.call("connections.get", {"id": cid})["result"]["safe_mode"] is False


def test_set_safe_mode_errors() -> None:
    api = BridgeApi()
    assert (
        api.call("connections.set_safe_mode", {"id": 99, "enabled": True})["error"]["code"]
        == "connection_not_found"
    )
    bad = api.call("connections.set_safe_mode", {"id": 1, "enabled": "no"})
    assert bad["error"]["code"] == "invalid_params"


def test_open_uses_read_only_session_while_safe_mode_is_on(probe: Probe) -> None:
    api = BridgeApi()
    cid = create(api)
    api.call("connections.open", {"id": cid})
    assert probe.calls[-1].read_only is True
    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    api.call("connections.open", {"id": cid})
    assert probe.calls[-1].read_only is False


def test_form_test_is_always_read_only(probe: Probe) -> None:
    BridgeApi().call("connections.test", {"connection": FORM, "password": "p"})
    assert probe.calls[-1].read_only is True
