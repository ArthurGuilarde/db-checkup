"""Clientes conectados com sessão simulada, e o comando da ponte."""

from __future__ import annotations

from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.clients import MAX_SESSIONS, QUERY_MAX_CHARS, NotReadOnlyError, read_clients
from dbcheckup.clients.reader import _MY, _PG, mysql_state, pg_state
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
    2,
    1024,  # track_activity_query_size
)
MY_BASE = (17, "app", "billing", "10.0.0.5:51000", "shop", "Sleep", 1, "", 95, 120, "")
MY_ROW = (*MY_BASE, "RUNNING", 3, 4, 2)
# sessão em ROLLING BACK (caso de produção no MySQL 8.0.42): 201 mil linhas sendo desfeitas
RB_BASE = (7369962, "rpa", "", "10.0.0.9:40000", "shop", "Sleep", 1, "DELETE FROM t", 240)
MY_ROLLBACK = (*RB_BASE, 3743, "", "ROLLING BACK", 201_034, 296_000, 1)


def test_postgres_sessions() -> None:
    session = FakeSession([PG_ROW])
    clients = read_clients(session)
    assert clients == {
        "engine": "postgresql",
        "truncated": False,
        "query_limit": {"name": "track_activity_query_size", "bytes": 1024},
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
                "trx_rows_modified": None,
                "trx_rows_locked": None,
                "trx_tables_locked": 2,
                "own": False,
                "query_cut": None,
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
    assert (item["trx_rows_modified"], item["trx_rows_locked"]) == (3, 4)
    assert item["trx_tables_locked"] == 2


def test_mysql_rolling_back_transaction_is_its_own_state() -> None:
    """Transação em ROLLING BACK não é "transação esquecida"; mostra as linhas desfeitas."""
    clients = read_clients(FakeSession([MY_ROLLBACK], version=parse_mysql_version("8.0.42")))
    item = clients["sessions"][0]
    assert item["state"] == "rolling_back"
    assert (item["trx_rows_modified"], item["trx_rows_locked"]) == (201_034, 296_000)


def test_mysql_idle_seconds_count_from_the_end_of_the_last_statement() -> None:
    """Sessão parada conta desde o fim da última instrução (TIMER_END), nunca mais que o
    `processlist_time`."""
    assert "timer_end" in _MY
    assert "LEAST(t.processlist_time" in _MY
    assert "'Sleep'" in _MY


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
    # em rollback, qualquer comando vira o estado próprio
    assert mysql_state(command, in_trx, "ROLLING BACK") == "rolling_back"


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
    assert result["rules_run"] == 6  # 2 antigas + 4 novas do PostgreSQL
    assert {e["rule_id"].split(".")[1] for e in result["errors"]} == {"clients"}
    # Referência do filtro de Duração e a margem de Configurações (padrão 20%)
    assert "session_limits" in result
    assert result["duration_margin_pct"] == 20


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


def test_session_limits_fall_back_to_settings_when_server_has_none() -> None:
    """sem limite no servidor, entra o limite de Configurações."""
    from dbcheckup.bridge.commands import with_app_references

    limits: Any = {
        "active": {"name": "max_execution_time", "seconds": None},
        "idle": {"name": "wait_timeout", "seconds": 1200.0},
        "idle_in_transaction": {"name": "wait_timeout", "seconds": 1200.0},
    }
    out = with_app_references(limits, {"long_query_seconds": 90.0}, "pt")
    assert out is not None
    active = out["active"]
    assert active is not None
    # valor efetivo da conexão, com o nome do limite em Configurações
    assert active["seconds"] is None
    assert active["name"] == "max_execution_time"
    assert active.get("app_reference") == {
        "param": "long_query_seconds",
        "label": "Consulta longa: avisar a partir de (s)",
        "seconds": 90.0,
    }
    # com limite no servidor, ele continua valendo
    assert out["idle_in_transaction"] == {"name": "wait_timeout", "seconds": 1200.0}
    assert out["idle"] == {"name": "wait_timeout", "seconds": 1200.0}


def test_session_limits_idle_transaction_and_defaults() -> None:
    """transação parada sem limite usa idle_in_tx_seconds; sem valor salvo, o padrão."""
    from dbcheckup.bridge.commands import with_app_references

    limits: Any = {
        "active": {"name": "statement_timeout", "seconds": None},
        "idle": {"name": "idle_session_timeout", "seconds": None},
        "idle_in_transaction": None,
    }
    out = with_app_references(limits, {}, "en")
    assert out is not None
    assert out["active"] is not None
    assert out["active"].get("app_reference", {}).get("seconds") == 60.0
    assert out["active"].get("app_reference", {}).get("label") == "Long query: warn from (s)"
    tx = out["idle_in_transaction"]
    assert tx is not None
    assert tx.get("app_reference", {}).get("param") == "idle_in_tx_seconds"
    assert tx.get("app_reference", {}).get("seconds") == 30.0
    # parada sem limite não tem equivalente em Configurações: continua sem referência
    assert out["idle"] == {"name": "idle_session_timeout", "seconds": None}
    assert with_app_references(None, {}, "pt") is None


# --- consulta longa inteira para copiar ---------------------------------------------------


class RoutedSession(FakeSession):
    """Responde a lista de sessões e, à parte, a leitura de `information_schema.processlist`."""

    def __init__(
        self,
        rows: list[tuple[Any, ...]],
        full: list[tuple[Any, ...]] | Exception,
        *,
        version: ServerVersion,
    ) -> None:
        super().__init__(rows, version=version)
        self.full = full

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        if "information_schema.processlist" in sql:
            self.sql.append(sql)
            if isinstance(self.full, Exception):
                raise self.full
            return self.full
        return super().fetch_all(sql, params)


def _my_row(
    pid: int, command: str, query: str, *, running: bool, limit: int = 1024
) -> tuple[Any, ...]:
    return (
        pid,
        "app",
        "",
        "10.0.0.5:1",
        "shop",
        command,
        0,
        query,
        5,
        None,
        "",
        "",
        None,
        None,
        None,
        running,
        limit,
    )


LONG_SQL = "SELECT " + ", ".join(f"{i} AS c{i}" for i in range(3000))


def test_mysql_running_query_comes_whole_from_processlist() -> None:
    """o performance_schema corta a consulta em execução em 1024 bytes; o app traz o
    texto inteiro de information_schema.PROCESSLIST e a consulta não fica marcada como cortada."""
    cut = LONG_SQL[:1024]
    session = RoutedSession(
        [_my_row(30, "Query", cut, running=True)],
        [(30, LONG_SQL)],
        version=parse_mysql_version("8.0.42"),
    )
    clients = read_clients(session)
    item = clients["sessions"][0]
    assert item["query"] == LONG_SQL
    assert item["query_cut"] is None
    assert clients["query_limit"] == {
        "name": "performance_schema_max_sql_text_length",
        "bytes": 1024,
    }
    assert any("information_schema.processlist" in sql and "30" in sql for sql in session.sql)


def test_mysql_short_queries_do_not_read_processlist() -> None:
    """consulta que coube no performance_schema não faz leitura extra."""
    session = RoutedSession(
        [_my_row(31, "Query", "SELECT 1", running=True)], [], version=parse_mysql_version("8.4.13")
    )
    item = read_clients(session)["sessions"][0]
    assert (item["query"], item["query_cut"]) == ("SELECT 1", None)
    assert not any("information_schema.processlist" in sql for sql in session.sql)


def test_mysql_idle_last_query_stays_cut_by_the_server() -> None:
    """a última consulta de uma sessão parada só existe cortada no performance_schema:
    fica marcada como cortada pelo servidor, sem tentar o PROCESSLIST (que não a tem)."""
    session = RoutedSession(
        [_my_row(32, "Sleep", LONG_SQL[:1024], running=False)],
        [(32, LONG_SQL)],
        version=parse_mysql_version("8.0.42"),
    )
    item = read_clients(session)["sessions"][0]
    assert item["query"] == LONG_SQL[:1024]
    assert item["query_cut"] == "server"
    assert not any("information_schema.processlist" in sql for sql in session.sql)


def test_mysql_processlist_unavailable_keeps_the_cut_mark() -> None:
    """sem information_schema.PROCESSLIST (removida num MySQL futuro), o texto segue
    cortado e marcado, sem derrubar a leitura."""
    session = RoutedSession(
        [_my_row(33, "Query", LONG_SQL[:1024], running=True)],
        DbAccessError(ErrorKind.QUERY_FAILED, "Unknown table 'PROCESSLIST'"),
        version=parse_mysql_version("26.10.0"),
    )
    item = read_clients(session)["sessions"][0]
    assert item["query_cut"] == "server"


def test_postgres_query_at_track_activity_query_size_is_marked_cut() -> None:
    """o PostgreSQL guarda até track_activity_query_size - 1 bytes; a consulta nesse
    tamanho fica marcada como cortada pelo servidor, com o parâmetro na resposta."""
    row = list(PG_ROW)
    row[6] = LONG_SQL[:1023]
    clients = read_clients(FakeSession([tuple(row)]))
    assert clients["sessions"][0]["query_cut"] == "server"
    assert clients["query_limit"] == {"name": "track_activity_query_size", "bytes": 1024}
    assert "track_activity_query_size" in _PG


def test_query_longer_than_the_app_limit_is_cut_by_the_app() -> None:
    """o app não corta mais em 2000 caracteres; só acima de QUERY_MAX_CHARS, e marca."""
    assert QUERY_MAX_CHARS >= 100_000
    row = list(PG_ROW)
    row[6] = "x" * 5000
    row[13] = 1_048_576
    assert read_clients(FakeSession([tuple(row)]))["sessions"][0]["query"] == "x" * 5000
    row[6] = "x" * (QUERY_MAX_CHARS + 1)
    item = read_clients(FakeSession([tuple(row)]))["sessions"][0]
    assert (len(item["query"]), item["query_cut"]) == (QUERY_MAX_CHARS, "app")
    assert "2000)" not in _PG
    assert "2000)" not in _MY
