"""Limites por usuário: comandos exatos, leitura e antes/depois pela ponte."""

from __future__ import annotations

from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import (
    DbAccessError,
    ErrorKind,
    ServerVersion,
    parse_mysql_version,
    parse_postgres_version,
)
from dbcheckup.interventions import (
    InterventionError,
    all_interventions,
    get_intervention,
    render_sql,
    render_statements,
)
from dbcheckup.server import NotReadOnlyError, read_user_limits

PG_PARAMS = ["idle_session_timeout", "idle_in_transaction_session_timeout", "statement_timeout"]
MYSQL_KEYWORDS = {
    "max_user_connections": "MAX_USER_CONNECTIONS",
    "max_connections_per_hour": "MAX_CONNECTIONS_PER_HOUR",
    "max_queries_per_hour": "MAX_QUERIES_PER_HOUR",
}


@pytest.mark.parametrize("name", PG_PARAMS)
def test_postgres_role_commands_are_exact(name: str) -> None:
    item = get_intervention(f"postgresql.user.set_{name}")
    assert render_statements(item, {"role": "app", "value": 5000}) == [
        f'ALTER ROLE "app" SET {name} = 5000'
    ]
    reset = get_intervention(f"postgresql.user.reset_{name}")
    assert render_statements(reset, {"role": "app"}) == [f'ALTER ROLE "app" RESET {name}']
    assert item.user_setting == reset.user_setting == name


def test_postgres_connection_limit_and_role_name_quoting() -> None:
    item = get_intervention("postgresql.user.set_connection_limit")
    assert render_sql(item, {"role": 'we"ird', "value": 3}) == (
        'ALTER ROLE "we""ird" CONNECTION LIMIT 3'
    )
    reset = get_intervention("postgresql.user.reset_connection_limit")
    assert render_sql(reset, {"role": "app"}) == 'ALTER ROLE "app" CONNECTION LIMIT -1'


@pytest.mark.parametrize(("name", "keyword"), MYSQL_KEYWORDS.items())
def test_mysql_account_commands_are_exact(name: str, keyword: str) -> None:
    item = get_intervention(f"mysql.user.set_{name}")
    assert render_sql(item, {"user": "app", "host": "10.%", "value": 5}) == (
        f"ALTER USER 'app'@'10.%' WITH {keyword} 5"
    )
    reset = get_intervention(f"mysql.user.reset_{name}")
    assert render_sql(reset, {"user": "o'neil", "host": "%"}) == (
        f"ALTER USER 'o''neil'@'%' WITH {keyword} 0"
    )


@pytest.mark.parametrize(
    ("intervention", "params"),
    [
        ("postgresql.user.set_statement_timeout", {"role": "a", "value": -1}),
        ("postgresql.user.set_connection_limit", {"role": "a", "value": 0}),
        ("mysql.user.set_max_user_connections", {"user": "a", "host": "%", "value": 0}),
        ("mysql.user.set_max_user_connections", {"user": "a", "host": "%", "value": "1; DROP"}),
        ("mysql.user.set_max_user_connections", {"user": "a", "value": 1}),
    ],
)
def test_bad_values_and_missing_account_are_refused(
    intervention: str, params: dict[str, Any]
) -> None:
    with pytest.raises(InterventionError) as err:
        render_sql(get_intervention(intervention), params)
    assert err.value.code == "invalid_params"


def test_every_user_limit_has_both_languages_when_text_and_docs() -> None:
    items = [i for i in all_interventions() if ".user." in i.id and ".access." not in i.id]
    assert len(items) == 2 * (4 + 3)
    for item in items:
        assert item.applies
        assert item.applies["pt"]
        assert item.applies["en"]
        assert item.docs
        assert item.user_setting


class Session:
    """Sessão simulada com os limites de um papel (PostgreSQL) ou de uma conta (MySQL)."""

    def __init__(self, engine: str) -> None:
        self.engine = engine
        self.own: dict[str, str] = {}
        self.writes: list[str] = []
        self.read_only = True
        self.denied = False
        self.version: ServerVersion = (
            parse_postgres_version(170012)
            if engine == "postgresql"
            else parse_mysql_version("8.4.13")
        )

    @property
    def server_version(self) -> ServerVersion:
        return self.version

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        if sql.startswith(("ALTER ROLE", "ALTER USER")):
            self.writes.append(sql)
            self._apply(sql)
            return []
        if "rolconnlimit FROM pg_catalog.pg_roles WHERE rolname" in sql:
            return [(int(self.own.get("connection_limit", "-1")),)]
        if "pg_db_role_setting s" in sql and "WHERE r.rolname" in sql:
            return [(f"{k}={v}",) for k, v in self.own.items() if k != "connection_limit"]
        if "FROM pg_catalog.pg_settings WHERE name = ANY" in sql:
            return [("statement_timeout", "30000"), ("max_connections", "100")]
        if "FROM mysql.user" in sql:
            if self.denied:
                raise DbAccessError(ErrorKind.PERMISSION_DENIED, "negado")
            return [
                (
                    int(self.own.get("max_user_connections", "0")),
                    int(self.own.get("max_connections_per_hour", "0")),
                    int(self.own.get("max_queries_per_hour", "0")),
                )
            ]
        if "@@GLOBAL.max_user_connections" in sql:
            return [(0,)]
        raise AssertionError(sql)

    def _apply(self, sql: str) -> None:
        if " RESET " in sql:
            self.own.pop(sql.rsplit(" ", 1)[1], None)
        elif "CONNECTION LIMIT" in sql:
            value = sql.rsplit(" ", 1)[1]
            if value == "-1":
                self.own.pop("connection_limit", None)
            else:
                self.own["connection_limit"] = value
        elif " SET " in sql:
            name, value = sql.split(" SET ")[1].split(" = ")
            self.own[name] = value
        else:
            words = sql.split(" WITH ")[1].split()
            name = {v: k for k, v in MYSQL_KEYWORDS.items()}[words[0]]
            if words[1] == "0":
                self.own.pop(name, None)
            else:
                self.own[name] = words[1]

    def close(self) -> None:
        pass


def test_read_postgres_user_and_server_values() -> None:
    """Valor próprio e o do servidor lado a lado."""
    session = Session("postgresql")
    session.own = {"statement_timeout": "5000", "connection_limit": "4"}
    info = read_user_limits(session, "app")  # type: ignore[arg-type]
    limits = {lim["name"]: lim for lim in info["limits"]}
    assert limits["statement_timeout"]["user_value"] == "5000"
    assert limits["statement_timeout"]["server_value"] == "30000"
    assert limits["connection_limit"]["user_value"] == "4"
    assert limits["connection_limit"]["server_value"] == "100"
    assert "idle_session_timeout" not in limits  # a sessão simulada diz que o servidor não o tem
    assert info["found"] is True


def test_read_mysql_account_and_permission() -> None:
    session = Session("mysql")
    session.own = {"max_user_connections": "7"}
    info = read_user_limits(session, "app", "10.%")  # type: ignore[arg-type]
    limits = {lim["name"]: lim for lim in info["limits"]}
    assert limits["max_user_connections"]["user_value"] == "7"
    assert limits["max_queries_per_hour"]["user_value"] is None
    denied = Session("mysql")
    denied.denied = True
    assert read_user_limits(denied, "app", "%")["readable"] is False  # type: ignore[arg-type]


def test_read_needs_read_only_session() -> None:
    session = Session("mysql")
    session.read_only = False
    with pytest.raises(NotReadOnlyError):
        read_user_limits(session, "app", "%")  # type: ignore[arg-type]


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


def test_run_reports_user_before_and_after_and_logs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Antes e depois do usuário, comando e registro."""
    session = Session("postgresql")
    api, cid = _api(monkeypatch, "postgresql", session)
    res = api.call(
        "interventions.run",
        {
            "id": cid,
            "intervention": "postgresql.user.set_statement_timeout",
            "params": {"role": "app", "value": 5000},
            "confirmed": True,
        },
    )
    assert res["ok"] is True, res
    change = res["result"]["change"]
    assert (change["scope"], change["name"], change["before"], change["after"]) == (
        "user",
        "statement_timeout",
        "",
        "5000",
    )
    assert session.writes == ['ALTER ROLE "app" SET statement_timeout = 5000']
    reset = api.call(
        "interventions.run",
        {
            "id": cid,
            "intervention": "postgresql.user.reset_statement_timeout",
            "params": {"role": "app"},
            "confirmed": True,
        },
    )
    assert (reset["result"]["change"]["before"], reset["result"]["change"]["after"]) == ("5000", "")
    entry = api.call("interventions.log", {"id": cid})["result"][0]
    assert entry["intervention_id"] == "postgresql.user.reset_statement_timeout"
    assert entry["sql"] == 'ALTER ROLE "app" RESET statement_timeout'


def test_run_mysql_account_and_safe_mode_blocks(monkeypatch: pytest.MonkeyPatch) -> None:
    session = Session("mysql")
    api, cid = _api(monkeypatch, "mysql", session)
    params = {"user": "app", "host": "10.%", "value": 3}
    res = api.call(
        "interventions.run",
        {
            "id": cid,
            "intervention": "mysql.user.set_max_user_connections",
            "params": params,
            "confirmed": True,
        },
    )
    assert res["result"]["change"]["after"] == "3"
    assert session.writes == ["ALTER USER 'app'@'10.%' WITH MAX_USER_CONNECTIONS 3"]
    api.call("connections.set_safe_mode", {"id": cid, "enabled": True})
    blocked = api.call(
        "interventions.run",
        {
            "id": cid,
            "intervention": "mysql.user.set_max_user_connections",
            "params": params,
            "confirmed": True,
        },
    )
    assert blocked["ok"] is False
    assert blocked["error"]["code"] == "safe_mode_on"
    assert len(session.writes) == 1


def test_users_limits_command(monkeypatch: pytest.MonkeyPatch) -> None:
    session = Session("postgresql")
    session.own = {"statement_timeout": "5000"}
    api, cid = _api(monkeypatch, "postgresql", session)
    api.call("connections.open", {"id": cid, "password": "p"})
    res = api.call("users.limits", {"id": cid, "user": "app"})
    assert res["ok"] is True, res
    assert res["result"]["limits"][0]["user_value"] == "5000"
