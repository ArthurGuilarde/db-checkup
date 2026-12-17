"""Editar os limites do servidor: comandos exatos, faixas e antes/depois pela ponte."""

from __future__ import annotations

from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.interventions import (
    InterventionError,
    all_interventions,
    get_intervention,
    render_sql,
    render_statements,
)
from dbcheckup.server import read_setting, unit_of

PG = [
    "idle_session_timeout",
    "idle_in_transaction_session_timeout",
    "statement_timeout",
    "lock_timeout",
    "max_connections",
]
MYSQL = [
    "wait_timeout",
    "interactive_timeout",
    "max_execution_time",
    "net_read_timeout",
    "net_write_timeout",
    "lock_wait_timeout",
    "innodb_lock_wait_timeout",
    "max_connections",
]


@pytest.mark.parametrize("name", PG)
def test_postgres_commands_are_exact(name: str) -> None:
    item = get_intervention(f"postgresql.server.set_{name}")
    assert render_statements(item, {"value": 5000}) == [
        f"ALTER SYSTEM SET {name} = 5000",
        "SELECT pg_reload_conf()",
    ]
    reset = get_intervention(f"postgresql.server.reset_{name}")
    assert render_statements(reset, {}) == [f"ALTER SYSTEM RESET {name}", "SELECT pg_reload_conf()"]
    assert item.setting == reset.setting == name


@pytest.mark.parametrize("name", MYSQL)
def test_mysql_commands_are_exact(name: str) -> None:
    item = get_intervention(f"mysql.server.set_{name}")
    assert render_statements(item, {"value": 600}) == [f"SET PERSIST {name} = 600"]
    reset = get_intervention(f"mysql.server.reset_{name}")
    assert render_statements(reset, {}) == [f"SET PERSIST {name} = DEFAULT"]
    assert item.setting == name


def test_every_limit_intervention_has_both_languages_and_a_when_text() -> None:
    items = [i for i in all_interventions() if ".server." in i.id]
    assert len(items) == 2 * (len(PG) + len(MYSQL))
    for item in items:
        assert item.applies
        assert item.applies["pt"]
        assert item.applies["en"]
        assert item.docs


def test_max_connections_of_postgres_says_it_needs_a_restart() -> None:
    item = get_intervention("postgresql.server.set_max_connections")
    assert item.applies is not None
    assert "reiniciar" in item.applies["pt"]
    assert "restarting" in item.applies["en"]
    other = get_intervention("postgresql.server.set_statement_timeout")
    assert other.applies is not None
    assert "sem reiniciar" in other.applies["pt"]


@pytest.mark.parametrize(
    ("intervention", "value"),
    [
        ("postgresql.server.set_statement_timeout", -1),
        ("postgresql.server.set_statement_timeout", 2_147_483_648),
        ("postgresql.server.set_max_connections", 0),
        ("mysql.server.set_wait_timeout", 0),
        ("mysql.server.set_max_connections", 100_001),
        ("mysql.server.set_wait_timeout", "dez"),
        ("mysql.server.set_wait_timeout", "1; DROP TABLE x"),
    ],
)
def test_values_out_of_range_or_not_numbers_are_refused(
    intervention: str, value: int | str
) -> None:
    with pytest.raises(InterventionError) as err:
        render_sql(get_intervention(intervention), {"value": value})
    assert err.value.code == "invalid_params"


def test_range_is_shown_to_the_interface() -> None:
    api = BridgeApi()
    listed = api.call("interventions.list", {"engine": "mysql"})["result"]
    wait = next(i for i in listed if i["id"] == "mysql.server.set_wait_timeout")
    assert wait["params"] == [{"name": "value", "kind": "int", "minimum": 1, "maximum": 31_536_000}]


def test_units() -> None:
    assert (unit_of("statement_timeout"), unit_of("wait_timeout"), unit_of("max_connections")) == (
        "ms",
        "s",
        "count",
    )
    assert unit_of("nada") == ""


class Session:
    """Sessão simulada: o limite muda quando o comando de escrita roda."""

    def __init__(self, engine: str, value: str, pending: bool = False) -> None:
        self.engine = engine
        self.value = value
        self.pending = pending
        self.writes: list[str] = []
        self.closed = False

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        if sql.startswith(("ALTER SYSTEM SET", "SET PERSIST")):
            self.writes.append(sql)
            if "max_connections" not in sql:
                self.value = sql.rsplit("= ", 1)[1]
            else:
                self.pending = True
            return []
        if sql.startswith("SELECT pg_reload_conf"):
            self.writes.append(sql)
            return [(True,)]
        if "pg_settings" in sql:
            return [(self.value, self.pending)]
        if "SHOW GLOBAL VARIABLES" in sql:
            return [(params[0], self.value)]
        raise AssertionError(sql)

    def close(self) -> None:
        self.closed = True


def _api(monkeypatch: pytest.MonkeyPatch, engine: str, session: Session) -> tuple[BridgeApi, int]:
    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", lambda _p: session)
    api = BridgeApi()
    form = {
        "name": "X",
        "engine": engine,
        "host": "h",
        "port": 1,
        "username": "u",
        "database": "shop",
    }
    cid = int(api.call("connections.create", {"connection": form, "password": "p"})["result"]["id"])
    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    return api, cid


def test_run_reports_before_and_after_for_postgres(monkeypatch: pytest.MonkeyPatch) -> None:
    session = Session("postgresql", "0")
    api, cid = _api(monkeypatch, "postgresql", session)
    res = api.call(
        "interventions.run",
        {
            "id": cid,
            "intervention": "postgresql.server.set_statement_timeout",
            "params": {"value": 5000},
            "confirmed": True,
        },
    )
    assert res["ok"] is True, res
    assert res["result"]["change"] == {
        "name": "statement_timeout",
        "unit": "ms",
        "before": "0",
        "after": "5000",
        "pending_restart": False,
        "scope": "server",
    }
    assert session.writes == [
        "ALTER SYSTEM SET statement_timeout = 5000",
        "SELECT pg_reload_conf()",
    ]
    entry = api.call("interventions.log", {"id": cid})["result"][0]
    assert entry["sql"].startswith("ALTER SYSTEM SET statement_timeout = 5000")
    assert entry["status"] == "ok"


def test_run_reports_pending_restart(monkeypatch: pytest.MonkeyPatch) -> None:
    session = Session("postgresql", "100")
    api, cid = _api(monkeypatch, "postgresql", session)
    res = api.call(
        "interventions.run",
        {
            "id": cid,
            "intervention": "postgresql.server.set_max_connections",
            "params": {"value": 200},
            "confirmed": True,
        },
    )
    change = res["result"]["change"]
    assert (change["before"], change["after"], change["pending_restart"]) == ("100", "100", True)


def test_run_reports_before_and_after_for_mysql(monkeypatch: pytest.MonkeyPatch) -> None:
    session = Session("mysql", "28800")
    api, cid = _api(monkeypatch, "mysql", session)
    res = api.call(
        "interventions.run",
        {
            "id": cid,
            "intervention": "mysql.server.set_wait_timeout",
            "params": {"value": 600},
            "confirmed": True,
        },
    )
    assert res["result"]["change"]["before"] == "28800"
    assert res["result"]["change"]["after"] == "600"
    assert session.writes == ["SET PERSIST wait_timeout = 600"]


def test_read_setting_returns_none_when_the_server_does_not_have_it() -> None:
    class Empty:
        def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
            return []

    assert read_setting(Empty(), "postgresql", "idle_session_timeout") is None  # type: ignore[arg-type]
    assert read_setting(Empty(), "mysql", "wait_timeout") is None  # type: ignore[arg-type]


def test_safe_mode_blocks_and_nothing_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    session = Session("postgresql", "0")
    api, cid = _api(monkeypatch, "postgresql", session)
    api.call("connections.set_safe_mode", {"id": cid, "enabled": True})
    res = api.call(
        "interventions.run",
        {
            "id": cid,
            "intervention": "postgresql.server.set_statement_timeout",
            "params": {"value": 5000},
            "confirmed": True,
        },
    )
    assert res["error"]["code"] == "safe_mode_on"
    assert session.writes == []
