"""Editor SQL: execução, texto por conexão, leitura x escrita e modo seguro."""

from __future__ import annotations

import datetime as dt
import decimal
import uuid
from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import (
    ConnectionParams,
    DbAccessError,
    ErrorKind,
    QueryResult,
    ServerVersion,
    parse_postgres_version,
)
from dbcheckup.editor import classify, json_value, run_statements, write_statements
from dbcheckup.live import live_connections
from dbcheckup.sampling import Sampler


class FakeSession:
    def __init__(self, params: ConnectionParams | None = None) -> None:
        self.params = params
        self.closed = False
        self.ran: list[str] = []
        self.answers: dict[str, QueryResult | Exception] = {}

    @property
    def server_version(self) -> ServerVersion:
        return parse_postgres_version(170012)

    @property
    def read_only(self) -> bool:
        return True if self.params is None else self.params.read_only

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        return []

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
        return QueryResult([], [])

    def run(self, sql: str, limit: int) -> QueryResult:
        self.ran.append(sql)
        answer = self.answers.get(sql, QueryResult(["Id", "Name"], [(1, "a"), (2, "b")][:limit]))
        if isinstance(answer, Exception):
            raise answer
        return QueryResult(answer.columns, answer.rows[:limit], answer.row_count)

    def close(self) -> None:
        self.closed = True


def test_json_values() -> None:
    assert json_value(decimal.Decimal("1.50")) == "1.50"
    assert (
        json_value(dt.datetime(2026, 12, 15, 10, 0, tzinfo=dt.UTC)) == "2026-12-15T10:00:00+00:00"
    )
    assert json_value(dt.date(2026, 12, 15)) == "2026-12-15"
    assert json_value(b"\x01\xff") == "\\x01ff"
    assert json_value({"a": [1, 2]}) == '{"a": [1, 2]}'
    assert json_value(float("nan")) == "nan"
    assert json_value(uuid.UUID(int=1)) == "00000000-0000-0000-0000-000000000001"
    assert json_value(None) is None
    assert json_value(True) is True
    assert json_value("x" * 20_000) == "x" * 10_000


def test_runs_in_order_keeps_column_case_and_cuts_rows() -> None:
    session = FakeSession()
    session.answers["UPDATE t SET a = 1"] = QueryResult([], [], 3)
    run = run_statements(session, ["SELECT 1", "UPDATE t SET a = 1"], max_rows=1)
    first, second = run["results"]
    assert first["columns"] == ["Id", "Name"]
    assert first["rows"] == [[1, "a"]]
    assert first["truncated"] is True
    assert second["columns"] == []
    assert second["row_count"] == 3
    assert run["stopped"] is False


def test_stops_at_the_first_error_with_the_database_message() -> None:
    session = FakeSession()
    session.answers["SELEC 1"] = DbAccessError(ErrorKind.QUERY_FAILED, 'syntax error at "SELEC"')
    run = run_statements(session, ["SELECT 1", "SELEC 1", "SELECT 2"])
    assert [r["sql"] for r in run["results"]] == ["SELECT 1", "SELEC 1"]
    error = run["results"][1]["error"]
    assert error is not None
    assert error["code"] == "query_failed"
    assert error["detail"] == 'syntax error at "SELEC"'
    assert run["stopped"] is True
    assert session.ran == ["SELECT 1", "SELEC 1"]


def test_connection_lost_is_not_swallowed() -> None:
    session = FakeSession()
    session.answers["SELECT 1"] = DbAccessError(ErrorKind.CONNECTION_LOST, "gone")
    with pytest.raises(DbAccessError):
        run_statements(session, ["SELECT 1"])


FORM = {
    "name": "PG",
    "engine": "postgresql",
    "host": "localhost",
    "port": 5432,
    "username": "u",
    "database": "shop",
}


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> list[FakeSession]:
    sessions: list[FakeSession] = []

    def fake_open(params: ConnectionParams) -> FakeSession:
        sessions.append(FakeSession(params))
        return sessions[-1]

    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", fake_open)
    monkeypatch.setattr(Sampler, "start", lambda self: None)
    monkeypatch.setattr(
        "dbcheckup.bridge.commands.probe", lambda params: parse_postgres_version(170012)
    )
    return sessions


def test_editor_needs_the_live_connection_and_has_its_own_session(
    opened: list[FakeSession],
) -> None:
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    res = api.call("editor.run", {"id": cid, "statements": ["SELECT 1"]})
    assert res["error"]["code"] == "not_connected"
    api.call("connections.open", {"id": cid})
    api.call("clients.list", {"id": cid})
    res = api.call("editor.run", {"id": cid, "statements": ["SELECT 1"], "max_rows": 1})
    assert res["ok"] is True, res
    assert res["result"]["results"][0]["rows"] == [[1, "a"]]
    assert res["result"]["read_only"] is True
    # a sessão das abas e a do editor são outras; as duas somente leitura
    assert len(opened) == 2
    editor = opened[1]
    assert editor.ran == ["SELECT 1"]
    assert editor.params is not None
    assert editor.params.read_only is True
    assert editor.params.statement_timeout_ms == 60_000
    api.call("editor.run", {"id": cid, "statements": ["SELECT 2"]})
    assert len(opened) == 2
    live_connections().close(cid)
    assert editor.closed


def test_editor_reconnects_when_the_database_drops_the_session(
    opened: list[FakeSession],
) -> None:
    """a sessão do editor cai no meio do comando e o servidor responde: o app abre
    outra sessão, nada é repetido sozinho e o próximo Executar funciona."""
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    api.call("connections.open", {"id": cid})
    api.call("editor.run", {"id": cid, "statements": ["SELECT 1"]})
    editor = opened[-1]
    editor.answers["SELECT 1"] = DbAccessError(ErrorKind.CONNECTION_LOST, "terminated")
    res = api.call("editor.run", {"id": cid, "statements": ["SELECT 1"]})
    assert res["error"]["code"] == "reconnected"
    assert live_connections().is_live(cid)
    assert editor.closed
    assert editor.ran == ["SELECT 1", "SELECT 1"]
    again = api.call("editor.run", {"id": cid, "statements": ["SELECT 1"]})
    assert again["ok"] is True
    assert opened[-1] is not editor


def test_editor_drops_the_connection_when_the_database_does(
    opened: list[FakeSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """sem conseguir abrir outra sessão, a conexão é desligada."""
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    api.call("connections.open", {"id": cid})
    api.call("editor.run", {"id": cid, "statements": ["SELECT 1"]})
    opened[-1].answers["SELECT 1"] = DbAccessError(ErrorKind.CONNECTION_LOST, "terminated")

    def unreachable(params: ConnectionParams) -> FakeSession:
        raise DbAccessError(ErrorKind.HOST_UNREACHABLE, "connection refused")

    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", unreachable)
    res = api.call("editor.run", {"id": cid, "statements": ["SELECT 1"]})
    assert res["error"]["code"] == "connection_lost"
    assert not live_connections().is_live(cid)


@pytest.mark.parametrize("statements", [[], ["  "], "SELECT 1", [1], ["SELECT 1"] * 101])
def test_bad_statements(opened: list[FakeSession], statements: Any) -> None:
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    res = api.call("editor.run", {"id": cid, "statements": statements})
    assert res["error"]["code"] == "invalid_params"


def test_text_is_kept_per_connection() -> None:
    api = BridgeApi()
    a = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    b = api.call("connections.create", {"connection": {**FORM, "name": "B"}, "password": "p"})[
        "result"
    ]["id"]
    assert api.call("editor.get_text", {"id": a})["result"]["text"] == ""
    api.call("editor.save_text", {"id": a, "text": "SELECT * FROM orders;"})
    api.call("editor.save_text", {"id": b, "text": "SELECT 2"})
    # outro processo (o app aberto de novo) lê o mesmo texto
    assert BridgeApi().call("editor.get_text", {"id": a})["result"]["text"] == (
        "SELECT * FROM orders;"
    )
    api.call("connections.delete", {"id": a})
    assert api.call("editor.get_text", {"id": a})["result"]["text"] == ""
    assert api.call("editor.get_text", {"id": b})["result"]["text"] == "SELECT 2"


# --- leitura x escrita, modo seguro, confirmação e limite de linhas ---

READS = [
    "SELECT 1",
    "select replace(a, 'x', 'y') from t",
    "-- c\n/* x */ (SELECT 1)",
    "WITH a AS (SELECT 1) SELECT * FROM a",
    "SELECT 'insert into t' AS x",
    'SELECT "update" FROM t',
    "SELECT `into` FROM t",
    "SELECT $$ delete $$",
    "SHOW TABLES",
    "DESC t",
    "TABLE t",
    "VALUES (1)",
    "EXPLAIN DELETE FROM t",
    "EXPLAIN ANALYZE SELECT 1",
    "EXPLAIN (ANALYZE false) DELETE FROM t",
    "BEGIN",
    "COMMIT",
]
WRITES = [
    "DELETE FROM t",
    "update t set a = 1",
    "INSERT INTO t VALUES (1)",
    "CREATE TABLE x (a int)",
    "DROP INDEX i",
    "TRUNCATE t",
    "WITH d AS (DELETE FROM t RETURNING *) SELECT * FROM d",
    "SELECT * INTO novo FROM t",
    "SELECT * FROM t INTO OUTFILE '/tmp/x'",
    "SELECT * FROM t FOR UPDATE",
    "EXPLAIN ANALYZE DELETE FROM t",
    "EXPLAIN (ANALYZE, BUFFERS) UPDATE t SET a = 1",
    "SET search_path TO x",
    "SET SESSION TRANSACTION READ WRITE",
    "BEGIN READ WRITE",
    "SELECT pg_terminate_backend(1)",
    "select set_config('default_transaction_read_only', 'off', false)",
    "KILL 3",
    "CALL p()",
    "VACUUM t",
    "frobnicate",
]


@pytest.mark.parametrize("sql", READS)
def test_reads(sql: str) -> None:
    assert classify(sql).kind == "read"


@pytest.mark.parametrize("sql", WRITES)
def test_writes(sql: str) -> None:
    assert classify(sql).kind == "write"


def test_write_positions() -> None:
    assert write_statements(["SELECT 1", "DELETE FROM t", "SHOW x"]) == [1]


def _connected(api: BridgeApi, safe: bool) -> int:
    cid: int = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    if not safe:
        res = api.call(
            "connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True}
        )
        assert res["ok"] is True, res
    assert api.call("connections.open", {"id": cid})["ok"] is True
    return cid


def test_safe_mode_never_sends_a_write(opened: list[FakeSession]) -> None:
    api = BridgeApi()
    cid = _connected(api, safe=True)
    res = api.call(
        "editor.run", {"id": cid, "statements": ["SELECT 1", "DELETE FROM t", "SELECT 2"]}
    )
    assert res["ok"] is True, res
    run = res["result"]
    assert run["read_only"] is True
    assert run["stopped"] is True
    error = run["results"][1]["error"]
    assert error["code"] == "safe_mode_write"
    editor = opened[-1]
    assert editor.params is not None
    assert editor.params.read_only is True
    assert editor.ran == ["SELECT 1"]


def test_write_needs_confirmation_without_safe_mode(opened: list[FakeSession]) -> None:
    api = BridgeApi()
    cid = _connected(api, safe=False)
    statements = ["SELECT 1", "UPDATE t SET a = 1"]
    res = api.call("editor.run", {"id": cid, "statements": statements})
    assert res["error"]["code"] == "confirmation_required"
    assert res["error"]["details"]["statements"] == ["UPDATE t SET a = 1"]
    assert res["error"]["details"]["indexes"] == [1]
    assert all(not s.ran for s in opened)
    res = api.call("editor.run", {"id": cid, "statements": statements, "confirmed": True})
    assert res["ok"] is True, res
    assert res["result"]["read_only"] is False
    editor = opened[-1]
    assert editor.params is not None
    assert editor.params.read_only is False
    assert editor.ran == statements


def test_reads_run_without_confirmation_without_safe_mode(opened: list[FakeSession]) -> None:
    api = BridgeApi()
    cid = _connected(api, safe=False)
    res = api.call("editor.run", {"id": cid, "statements": ["SELECT 1"]})
    assert res["ok"] is True, res


def test_row_limit_is_configurable(opened: list[FakeSession]) -> None:
    api = BridgeApi()
    assert api.call("editor.settings")["result"] == {
        "max_rows": 500,
        "choices": [100, 500, 1000, 5000, 10_000],
    }
    assert api.call("editor.set_settings", {"max_rows": 7})["error"]["code"] == "invalid_params"
    assert api.call("editor.set_settings", {"max_rows": 100})["result"]["max_rows"] == 100
    assert BridgeApi().call("editor.settings")["result"]["max_rows"] == 100
    cid = _connected(api, safe=True)
    res = api.call("editor.run", {"id": cid, "statements": ["SELECT 1"]})
    assert res["result"]["max_rows"] == 100
