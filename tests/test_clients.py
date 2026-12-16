"""Clientes conectados com sessão simulada, e o comando da ponte."""

from __future__ import annotations

from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.clients import MAX_SESSIONS, NotReadOnlyError, read_clients
from dbcheckup.clients.reader import mysql_state, pg_state
from dbcheckup.dbaccess import (
    DbAccessError,
    ErrorKind,
    QueryResult,
    ServerVersion,
    parse_mysql_version,
    parse_postgres_version,
)


class FakeSession:
    """Devolve as mesmas linhas para qualquer consulta, ou levanta o erro dado."""

    def __init__(
        self,
        rows: list[tuple[Any, ...]] | Exception,
        *,
        version: ServerVersion | None = None,
        read_only: bool = True,
    ) -> None:
        self.rows = rows
        self._version = version or parse_postgres_version(170012)
        self._read_only = read_only
        self.closed = False
        self.sql: list[str] = []

    @property
    def server_version(self) -> ServerVersion:
        return self._version

    @property
    def read_only(self) -> bool:
        return self._read_only

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        self.sql.append(sql)
        if isinstance(self.rows, Exception):
            raise self.rows
        return self.rows

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
        rows = self.fetch_all(sql, params)
        return QueryResult([f"c{i}" for i in range(len(rows[0]) if rows else 0)], rows)

    def close(self) -> None:
        self.closed = True


PG_ROW = (
    4242,
    "app",
    "billing",
    "10.0.0.5",
    "shop",
    "idle in transaction",
    "UPDATE orders SET status = 'x'",
    None,
    95,
    120,
    3600,
    "Client: ClientRead",
)
MY_ROW = (17, "app", "billing", "10.0.0.5:51000", "shop", "Sleep", 1, "", 95, 120, "")


def test_postgres_sessions() -> None:
    session = FakeSession([PG_ROW])
    clients = read_clients(session)
    assert clients == {
        "engine": "postgresql",
        "truncated": False,
        "sessions": [
            {
                "pid": 4242,
                "user": "app",
                "application": "billing",
                "client": "10.0.0.5",
                "database": "shop",
                "state": "idle_in_transaction",
                "state_raw": "idle in transaction",
                "query": "UPDATE orders SET status = 'x'",
                "query_seconds": None,
                "state_seconds": 95,
                "xact_seconds": 120,
                "connected_seconds": 3600,
                "wait": "Client: ClientRead",
                "own": False,
            }
        ],
    }
    # a sessão do próprio app e os processos internos ficam de fora
    assert "pg_backend_pid()" in session.sql[0]
    assert "client backend" in session.sql[0]


def test_mysql_sessions() -> None:
    clients = read_clients(FakeSession([MY_ROW], version=parse_mysql_version("8.4.13")))
    item = clients["sessions"][0]
    assert clients["engine"] == "mysql"
    assert item["state"] == "idle_in_transaction"
    assert item["state_raw"] == "Sleep"
    assert item["query_seconds"] is None
    assert (item["state_seconds"], item["xact_seconds"]) == (95, 120)


@pytest.mark.parametrize(
    ("raw", "state"),
    [
        ("active", "active"),
        ("idle", "idle"),
        ("idle in transaction", "idle_in_transaction"),
        ("idle in transaction (aborted)", "idle_in_transaction"),
        ("fastpath function call", "other"),
    ],
)
def test_postgres_state_is_normalized(raw: str, state: str) -> None:
    assert pg_state(raw) == state


@pytest.mark.parametrize(
    ("command", "in_trx", "state"),
    [
        ("Query", False, "active"),
        ("Execute", True, "active"),
        ("Sleep", False, "idle"),
        ("Sleep", True, "idle_in_transaction"),
        ("Connect", False, "other"),
    ],
)
def test_mysql_state_is_normalized(command: str, in_trx: bool, state: str) -> None:
    assert mysql_state(command, in_trx) == state


def test_refuses_session_that_can_write() -> None:
    with pytest.raises(NotReadOnlyError):
        read_clients(FakeSession([], read_only=False))


def test_many_sessions_are_cut_and_flagged() -> None:
    rows = [(i, *PG_ROW[1:]) for i in range(MAX_SESSIONS + 1)]
    clients = read_clients(FakeSession(rows))
    assert len(clients["sessions"]) == MAX_SESSIONS
    assert clients["truncated"] is True


FORM = {
    "name": "PG",
    "engine": "postgresql",
    "host": "localhost",
    "port": 5432,
    "username": "u",
    "database": "shop",
}


def test_bridge_returns_sessions_findings_and_read_time(monkeypatch: pytest.MonkeyPatch) -> None:
    session = FakeSession([PG_ROW])
    opened: list[Any] = []

    def fake_open(params: Any) -> FakeSession:
        opened.append(params)
        return session

    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", fake_open)
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    res = api.call("clients.list", {"id": cid})
    assert res["ok"] is True, res
    result = res["result"]
    assert opened[0].read_only is True
    assert session.closed
    assert result["clients"]["sessions"][0]["pid"] == 4242
    assert result["read_at"].endswith("+00:00")
    # só as regras da área clients rodam (a sessão de mentira não devolve as colunas delas)
    assert result["rules_run"] == 2
    assert {e["rule_id"].split(".")[1] for e in result["errors"]} == {"clients"}


def test_bridge_explains_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    session = FakeSession(DbAccessError(ErrorKind.PERMISSION_DENIED, "42501"))
    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", lambda _: session)
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM})["result"]["id"]
    assert api.call("clients.list", {"id": cid})["error"]["code"] == "password_required"
    res = api.call("clients.list", {"id": cid, "password": "x"})
    assert res["error"]["code"] == "permission_denied"
    assert res["error"]["details"] == {"detail": "42501"}
    assert session.closed
