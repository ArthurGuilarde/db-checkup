"""Cancelar consulta e encerrar sessão: declaração e recusa das sessões do próprio app."""

from __future__ import annotations

from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.interventions import get_intervention, render_sql

FORM = {
    "name": "PG",
    "engine": "postgresql",
    "host": "localhost",
    "port": 5432,
    "username": "u",
    "database": "shop",
}


@pytest.mark.parametrize(
    ("intervention", "sql"),
    [
        ("postgresql.sessions.cancel", "SELECT pg_cancel_backend(4242)"),
        ("postgresql.sessions.terminate", "SELECT pg_terminate_backend(4242)"),
        ("mysql.sessions.cancel", "KILL QUERY 4242"),
        ("mysql.sessions.terminate", "KILL 4242"),
    ],
)
def test_session_interventions_are_declared(intervention: str, sql: str) -> None:
    item = get_intervention(intervention)
    assert render_sql(item, {"pid": 4242}) == sql
    assert render_sql(item, {"pid": "4242"}) == sql
    assert item.session_param == "pid"
    for texts in (item.title, item.description, item.effect):
        assert texts["pt"]
        assert texts["en"]
        assert texts["pt"] != texts["en"]
    assert item.docs


def test_pid_must_be_an_integer() -> None:
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    res = api.call(
        "interventions.preview",
        {"id": cid, "intervention": "postgresql.sessions.terminate", "params": {"pid": "1; DROP"}},
    )
    assert res["error"]["code"] == "invalid_params"


def test_the_app_refuses_its_own_sessions(monkeypatch: pytest.MonkeyPatch) -> None:
    own: set[int] = {77}
    monkeypatch.setattr("dbcheckup.bridge.commands.own_session_pids", lambda host, port: own)
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    args: dict[str, Any] = {"id": cid, "intervention": "postgresql.sessions.cancel"}
    for command, extra in (
        ("interventions.preview", {}),
        ("interventions.run", {"confirmed": True}),
    ):
        res = api.call(command, {**args, "params": {"pid": 77}, **extra})
        assert res["error"]["code"] == "own_session", res
        assert res["error"]["details"] == {"pid": 77}
    assert api.call("interventions.preview", {**args, "params": {"pid": 78}})["ok"] is True
