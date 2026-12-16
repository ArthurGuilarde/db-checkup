"""Ligar o log de acesso: comandos em sequência e quando passam a valer."""

from __future__ import annotations

from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.interventions import (
    Intervention,
    Param,
    get_intervention,
    register,
    render_sql,
    render_statements,
    unregister,
)

TEXTS = {"pt": "Teste", "en": "Test"}


def test_enable_logs_are_declared_with_when_it_applies() -> None:
    pg = get_intervention("postgresql.logs.enable_connections")
    assert render_statements(pg, {}) == [
        "ALTER SYSTEM SET log_connections = on",
        "SELECT pg_reload_conf()",
    ]
    assert render_sql(pg, {}) == "ALTER SYSTEM SET log_connections = on;\nSELECT pg_reload_conf()"
    my = get_intervention("mysql.logs.enable_general_log")
    assert render_statements(my, {}) == [
        "SET GLOBAL log_output = 'TABLE'",
        "SET GLOBAL general_log = 'ON'",
    ]
    for item in (pg, my):
        assert item.applies is not None
        assert item.applies["pt"]
        assert item.applies["en"]
    assert pg.applies is not None
    assert "reload" in pg.applies["en"]
    assert my.applies is not None
    assert "restart" in my.applies["en"]


def test_values_are_not_split() -> None:
    item = Intervention(
        "test.multi",
        "postgresql",
        TEXTS,
        TEXTS,
        TEXTS,
        "SELECT {a:text};\nSELECT {b:int}",
        (Param("a", "text"), Param("b", "int")),
    )
    assert render_statements(item, {"a": "x;\ny", "b": 2}) == ["SELECT 'x;\ny'", "SELECT 2"]


class FakeSession:
    def __init__(self) -> None:
        self.sql: list[str] = []
        self.closed = False

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        self.sql.append(sql)
        return [(True,)] if "reload" in sql else []

    def close(self) -> None:
        self.closed = True


def test_run_executes_each_statement_and_logs_the_whole_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = FakeSession()
    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", lambda params: session)
    api = BridgeApi()
    form = {
        "name": "PG",
        "engine": "postgresql",
        "host": "localhost",
        "port": 5432,
        "username": "u",
        "database": "shop",
    }
    cid = api.call("connections.create", {"connection": form, "password": "p"})["result"]["id"]
    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    res = api.call(
        "interventions.run",
        {"id": cid, "intervention": "postgresql.logs.enable_connections", "confirmed": True},
    )
    assert res["ok"] is True, res
    assert session.sql == ["ALTER SYSTEM SET log_connections = on", "SELECT pg_reload_conf()"]
    assert res["result"]["result"] == "True"
    assert res["result"]["entry"]["sql"].startswith("ALTER SYSTEM SET log_connections = on;\n")
    preview = api.call(
        "interventions.preview",
        {"id": cid, "intervention": "postgresql.logs.enable_connections"},
    )["result"]
    assert preview["intervention"]["applies"]["pt"].startswith("Precisa de recarregar")


def test_unregistered_cleanup() -> None:
    item = register(Intervention("test.tmp", "mysql", TEXTS, TEXTS, TEXTS, "SELECT 1"))
    assert render_statements(item, {}) == ["SELECT 1"]
    unregister(item.id)
