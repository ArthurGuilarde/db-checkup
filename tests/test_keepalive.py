"""conexão ligada que não cai sozinha e consulta longa no editor SQL.

Cobre o ping das sessões paradas (manutenção e conferência antes do uso), a religação depois de
uma queda, o tempo limite do editor vindo de Configurações (0 = sem limite) e o botão Parar.
"""

from __future__ import annotations

import threading
import time
from typing import Any

import psycopg
import pymysql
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
from dbcheckup.dbaccess import mysql as mysql_access
from dbcheckup.dbaccess import postgres as pg_access
from dbcheckup.diagnostics import progress
from dbcheckup.editor import run_statements
from dbcheckup.live import live_connections
from dbcheckup.live import registry as live_registry
from dbcheckup.live.registry import (
    CHECK_IDLE_S,
    KEEPALIVE_MAX_S,
    KEEPALIVE_MIN_S,
    READ_SLOT,
    LiveConnection,
    keepalive_interval,
)
from dbcheckup.sampling import Sampler

FORM = {
    "name": "PG",
    "engine": "postgresql",
    "host": "localhost",
    "port": 5432,
    "username": "u",
    "database": "shop",
}
SLOW = "SELECT count(*) FROM orders o CROSS JOIN orders p"


class FakeSession:
    _next_pid = 100

    def __init__(self, params: ConnectionParams | None = None, idle_limit_s: int | None = None):
        self.params = params
        self.closed = False
        self.idle_limit_s = idle_limit_s
        self.pings = 0
        self.ping_error: Exception | None = None
        self.ran: list[str] = []
        self.queries: list[str] = []
        self.release = threading.Event()
        self.started = threading.Event()
        FakeSession._next_pid += 1
        self.backend_pid = FakeSession._next_pid

    @property
    def server_version(self) -> ServerVersion:
        return parse_postgres_version(170012)

    @property
    def read_only(self) -> bool:
        return True if self.params is None else self.params.read_only

    def ping(self) -> None:
        self.pings += 1
        if self.ping_error is not None:
            raise self.ping_error

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        return []

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
        self.queries.append(sql)
        return QueryResult([], [])

    def run(self, sql: str, limit: int) -> QueryResult:
        self.ran.append(sql)
        if sql == SLOW:
            self.started.set()
            self.release.wait(5)
            raise DbAccessError(ErrorKind.CANCELLED, "canceling statement due to user request")
        return QueryResult(["n"], [(1,)])

    def close(self) -> None:
        self.closed = True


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


def _live(sessions: list[FakeSession], idle_limit_s: int | None = None) -> LiveConnection:
    def opener(password: str, read_only: bool, timeout_ms: int | None) -> FakeSession:
        sessions.append(FakeSession(idle_limit_s=idle_limit_s))
        return sessions[-1]

    return LiveConnection(1, "segredo", opener)


# --- manter a conexão viva --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("limit", "expected"),
    [
        (1200, KEEPALIVE_MAX_S),  # wait_timeout de 20 min: pinga a cada 4 min, bem antes dos 20
        (300, 150.0),
        (4, KEEPALIVE_MIN_S),
        (None, KEEPALIVE_MAX_S),  # sem limite no servidor: ainda pinga (NAT, firewall)
        (0, KEEPALIVE_MAX_S),
    ],
)
def test_keepalive_interval_is_half_the_server_idle_limit(
    limit: int | None, expected: float
) -> None:
    """o ping vem antes do wait_timeout / idle_session_timeout do servidor."""
    assert keepalive_interval(FakeSession(idle_limit_s=limit)) == expected


def test_keepalive_pings_only_sessions_idle_for_the_interval() -> None:
    """a manutenção pinga a sessão parada; a usada há pouco fica quieta."""
    sessions: list[FakeSession] = []
    live = _live(sessions, idle_limit_s=1200)
    with live.reading():
        pass
    now = time.monotonic()
    assert live.keepalive(now) == 0
    assert live.keepalive(now + KEEPALIVE_MAX_S + 1) == 1
    assert sessions[0].pings == 1
    assert not sessions[0].closed


def test_keepalive_skips_a_session_running_a_command() -> None:
    """o ping nunca entra no meio de um comando do usuário."""
    sessions: list[FakeSession] = []
    live = _live(sessions)
    done = threading.Event()
    inside = threading.Event()

    def hold() -> None:
        with live.using("editor", read_only=True):
            inside.set()
            done.wait(5)

    worker = threading.Thread(target=hold)
    worker.start()
    inside.wait(5)
    try:
        assert live.keepalive(time.monotonic() + 10_000) == 0
        assert sessions[0].pings == 0
    finally:
        done.set()
        worker.join(5)


def test_keepalive_closes_a_session_that_no_longer_answers() -> None:
    """a sessão que o servidor já encerrou sai, e o próximo uso abre outra."""
    sessions: list[FakeSession] = []
    live = _live(sessions)
    with live.reading():
        pass
    sessions[0].ping_error = DbAccessError(ErrorKind.CONNECTION_LOST, "gone away")
    assert live.keepalive(time.monotonic() + KEEPALIVE_MAX_S + 1) == 0
    assert sessions[0].closed
    with live.reading() as session:
        assert session is sessions[1]


def test_idle_session_is_checked_and_replaced_before_use(monkeypatch: pytest.MonkeyPatch) -> None:
    """parada além do wait_timeout (app sem manutenção, computador dormindo), a
    sessão é conferida antes do comando e trocada sem erro para quem chamou."""
    sessions: list[FakeSession] = []
    live = _live(sessions)
    with live.reading():
        pass
    sessions[0].ping_error = DbAccessError(
        ErrorKind.CONNECTION_LOST, "(4031, 'The client was disconnected by the server')"
    )
    later = time.monotonic() + CHECK_IDLE_S + 1
    monkeypatch.setattr("dbcheckup.live.registry.time.monotonic", lambda: later)
    with live.reading() as session:
        assert session is sessions[1]
    assert sessions[0].closed
    assert sessions[0].pings == 1


def test_recent_session_is_used_without_ping() -> None:
    sessions: list[FakeSession] = []
    live = _live(sessions)
    with live.reading():
        pass
    with live.reading() as session:
        assert session is sessions[0]
    assert sessions[0].pings == 0


def test_revive_opens_a_new_read_session() -> None:
    """depois de uma queda, revive abre outra sessão de leitura com a senha."""
    sessions: list[FakeSession] = []
    live = _live(sessions)
    with live.reading():
        pass
    assert live.revive() is True
    assert sessions[0].closed
    with live.using(READ_SLOT, read_only=True) as session:
        assert session is sessions[1]


def test_revive_fails_when_no_session_opens() -> None:
    def opener(password: str, read_only: bool, timeout_ms: int | None) -> FakeSession:
        raise DbAccessError(ErrorKind.HOST_UNREACHABLE, "refused")

    assert LiveConnection(1, "x", opener).revive() is False


def test_registry_keepalive_goes_through_every_live_connection(
    opened: list[FakeSession],
) -> None:
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    api.call("connections.open", {"id": cid})
    api.call("editor.run", {"id": cid, "statements": ["SELECT 1"]})
    assert live_connections().keepalive(time.monotonic() + 10_000) == 1
    assert opened[-1].pings == 1


def test_keeper_thread_starts_with_the_first_connection(opened: list[FakeSession]) -> None:
    registry = live_registry.LiveConnections()
    try:
        registry.open(1, "x", lambda p, r, t: FakeSession())
        assert registry._keeper is not None
        assert registry._keeper.is_alive()
    finally:
        registry.stop_keeper()
        registry.close_all()


# --- tempo limite do editor (Configurações) ---------------------------------------------------


def test_editor_uses_the_time_limit_from_settings(opened: list[FakeSession]) -> None:
    """o editor usa o limite de Configurações (padrão 60 s), por conexão."""
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    api.call("connections.open", {"id": cid})
    api.call("editor.run", {"id": cid, "statements": ["SELECT 1"]})
    assert opened[-1].params is not None
    assert opened[-1].params.statement_timeout_ms == 60_000
    res = api.call("limits.set", {"id": "editor_timeout_s", "value": 0, "connection_id": cid})
    assert res["ok"] is True, res
    api.call("editor.run", {"id": cid, "statements": ["SELECT 1"]})
    assert opened[-1].params is not None
    assert opened[-1].params.statement_timeout_ms == 0


def test_editor_time_limit_is_listed_in_settings() -> None:
    res = BridgeApi().call("limits.list", {})
    assert res["ok"] is True, res
    item = next(p for p in res["result"]["limits"] if p["id"] == "editor_timeout_s")
    assert item["default"] == 60
    assert item["min"] == 0
    assert item["group"] == "performance"


def test_mysql_client_timeout_follows_the_limit() -> None:
    """com 0 o cliente MySQL espera sem prazo; com limite, um pouco além dele."""
    assert mysql_access._client_timeout(0) is None
    assert mysql_access._client_timeout(60_000) == 65
    assert mysql_access._client_timeout(500) == 6


# --- botão Parar ------------------------------------------------------------------------------


def test_cancel_classification() -> None:
    """o KILL QUERY e o pg_cancel_backend viram 'parado', não tempo limite."""
    killed = pymysql.err.OperationalError(1317, "Query execution was interrupted")
    assert mysql_access._classify_query(killed).kind == ErrorKind.CANCELLED
    timeout = pymysql.err.OperationalError(3024, "maximum statement execution time exceeded")
    assert mysql_access._classify_query(timeout).kind == ErrorKind.TIMEOUT
    user = psycopg.errors.QueryCanceled("canceling statement due to user request")
    assert pg_access._classify_query(user).kind == ErrorKind.CANCELLED
    limit = psycopg.errors.QueryCanceled("canceling statement due to statement timeout")
    assert pg_access._classify_query(limit).kind == ErrorKind.TIMEOUT


def test_cancelled_run_skips_the_next_statements() -> None:
    """depois do Parar, os comandos seguintes nem vão ao banco."""
    session = FakeSession()
    with progress.track("editor-run") as run:
        assert run is not None
        run.cancelled = True
        out = run_statements(session, ["SELECT 1", "SELECT 2"])
    assert session.ran == []
    assert out["cancelled"] is True
    assert out["stopped"] is True


@pytest.mark.parametrize(
    ("engine", "expected"),
    [("postgresql", "SELECT pg_cancel_backend({pid})"), ("mysql", "KILL QUERY {pid}")],
)
def test_stop_button_cancels_the_running_command(
    opened: list[FakeSession], engine: str, expected: str
) -> None:
    """Parar manda cancelar o comando por outra sessão; a do editor fica aberta e a
    execução volta como parada pelo usuário."""
    api = BridgeApi()
    form = {**FORM, "engine": engine, "port": 3306 if engine == "mysql" else 5432}
    cid = api.call("connections.create", {"connection": form, "password": "p"})["result"]["id"]
    api.call("connections.open", {"id": cid})
    api.call("editor.run", {"id": cid, "statements": ["SELECT 1"]})
    editor = opened[-1]
    answer: dict[str, Any] = {}

    def run() -> None:
        answer.update(
            api.call("editor.run", {"id": cid, "statements": [SLOW, "SELECT 2"], "run_id": "r1"})
        )

    worker = threading.Thread(target=run)
    worker.start()
    assert editor.started.wait(5), (answer, [s.ran for s in opened])
    res = api.call("editor.cancel", {"id": cid, "run_id": "r1"})
    editor.release.set()
    worker.join(5)
    assert res["ok"] is True, res
    assert res["result"]["sent"] == 1
    killer = opened[-1]
    assert killer is not editor
    assert killer.queries == [expected.format(pid=editor.backend_pid)]
    assert killer.closed
    assert not editor.closed
    assert answer["ok"] is True, answer
    assert answer["result"]["cancelled"] is True
    assert answer["result"]["results"][0]["error"]["code"] == "cancelled"
    assert "SELECT 2" not in editor.ran


def test_stop_with_nothing_running_sends_nothing(opened: list[FakeSession]) -> None:
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    api.call("connections.open", {"id": cid})
    count = len(opened)
    res = api.call("editor.cancel", {"id": cid})
    assert res["result"] == {"sent": 0}
    assert len(opened) == count


def test_stop_needs_a_live_connection() -> None:
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    assert api.call("editor.cancel", {"id": cid})["error"]["code"] == "not_connected"
