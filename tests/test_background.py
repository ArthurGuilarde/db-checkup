"""comando de escrita do MySQL que passa do tempo limite segue em segundo plano."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import (
    ConnectionParams,
    DbAccessError,
    ErrorKind,
    QueryResult,
    ServerVersion,
    parse_mysql_version,
)
from dbcheckup.live import background, live_connections
from dbcheckup.sampling import Sampler

FORM = {
    "name": "My",
    "engine": "mysql",
    "host": "localhost",
    "port": 3306,
    "username": "u",
    "database": "shop",
}
ALTER = "ALTER TABLE products ADD COLUMN extra int"


class Server:
    """Servidor de mentira: os comandos de `slow` só respondem quando `release` é ligado."""

    def __init__(self) -> None:
        self.sessions: list[FakeSession] = []
        self.slow = {ALTER}
        self.release = threading.Event()
        self.killed: set[int] = set()
        self.kills: list[str] = []
        self.failure: DbAccessError | None = None

    def open(self, params: ConnectionParams) -> FakeSession:
        self.sessions.append(FakeSession(self, params, 100 + len(self.sessions)))
        return self.sessions[-1]


class FakeSession:
    def __init__(self, server: Server, params: ConnectionParams, pid: int) -> None:
        self.server = server
        self.params = params
        self.backend_pid = pid
        self.closed = False
        self.ran: list[str] = []
        #: o cliente estava esperando sem limite quando cada comando rodou
        self.unbounded: list[bool] = []
        self._unbounded = False
        self.pings = 0

    @property
    def server_version(self) -> ServerVersion:
        return parse_mysql_version("8.0.46")

    @property
    def read_only(self) -> bool:
        return self.params.read_only

    def wait_for_server(self, unbounded: bool) -> None:
        self._unbounded = unbounded

    def ping(self) -> None:
        self.pings += 1

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        return self.run(sql, 100).rows

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
        if sql.startswith("KILL QUERY "):
            self.server.kills.append(sql)
            self.server.killed.add(int(sql.rsplit(maxsplit=1)[-1]))
        return QueryResult([], [])

    def run(self, sql: str, limit: int) -> QueryResult:
        self.ran.append(sql)
        self.unbounded.append(self._unbounded)
        if sql in self.server.slow:
            deadline = time.monotonic() + 10
            while not self.server.release.wait(0.01):
                if self.backend_pid in self.server.killed:
                    raise DbAccessError(ErrorKind.CANCELLED, "1317 interrupted")
                assert time.monotonic() < deadline, "o teste não liberou o comando"
            assert not self.closed, "a sessão foi fechada com o comando rodando"
            if self.server.failure is not None:
                raise self.server.failure
        if sql.startswith("SELECT"):
            return QueryResult(["a"], [(1,)])
        return QueryResult([], [], 3)

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    fake = Server()
    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", fake.open)
    monkeypatch.setattr(Sampler, "start", lambda self: None)
    monkeypatch.setattr(
        "dbcheckup.bridge.commands.probe", lambda params: parse_mysql_version("8.0.46")
    )
    monkeypatch.setattr("dbcheckup.bridge.commands.editor_timeout_ms", lambda id: 100)
    monkeypatch.setattr(background, "GRACE_S", 0.0)
    background.background_runs().clear()
    yield fake
    fake.release.set()
    _wait(lambda: all(j.state != "running" for j in background.background_runs().list()))
    background.background_runs().clear()


def _wait(condition: Any) -> None:
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, "não terminou"
        time.sleep(0.01)


def _connect(api: BridgeApi) -> int:
    cid = int(api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"])
    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    assert api.call("connections.open", {"id": cid})["ok"]
    return cid


def _run(api: BridgeApi, cid: int, *statements: str) -> dict[str, Any]:
    res = api.call("editor.run", {"id": cid, "statements": list(statements), "confirmed": True})
    assert res["ok"], res
    return dict(res["result"])


def _history(api: BridgeApi) -> list[dict[str, Any]]:
    entries = api.call("actions.list", {"kind": "editor_write"})["result"]["entries"]
    return list(entries)


def _job(api: BridgeApi, job_id: str) -> dict[str, Any]:
    return dict(api.call("editor.background_get", {"job_id": job_id})["result"])


def _finished(api: BridgeApi, job_id: str) -> dict[str, Any]:
    _wait(lambda: _job(api, job_id)["state"] != "running")
    return _job(api, job_id)


def _session_of(server: Server, sql: str) -> FakeSession:
    return next(s for s in server.sessions if sql in s.ran)


def test_write_over_the_limit_goes_to_background_and_the_rest_does_not_run(
    server: Server,
) -> None:
    """não vira erro; devolve o que terminou, o comando e quantos não vão rodar."""
    api = BridgeApi()
    cid = _connect(api)
    run = _run(api, cid, "INSERT INTO t VALUES (1)", ALTER, "UPDATE t SET a = 1", "SELECT 2")
    notice = run["background"]
    assert [r["sql"] for r in run["results"]] == ["INSERT INTO t VALUES (1)"]
    assert (notice["sql"], notice["index"], notice["skipped"]) == (ALTER, 1, 2)
    session = _session_of(server, ALTER)
    assert session.unbounded == [True, True]
    assert _history(api) == []
    server.release.set()
    _finished(api, notice["job_id"])
    assert session.ran == ["INSERT INTO t VALUES (1)", ALTER]
    assert session.closed


def test_background_command_ends_with_the_real_result_and_one_history_entry(
    server: Server,
) -> None:
    """resultado, duração e histórico só quando o comando termina."""
    api = BridgeApi()
    cid = _connect(api)
    job_id = _run(api, cid, ALTER)["background"]["job_id"]
    assert _job(api, job_id)["state"] == "running"
    assert api.call("editor.background_dismiss", {"job_id": job_id})["result"] is False
    time.sleep(0.2)
    server.release.set()
    job = _finished(api, job_id)
    assert job["state"] == "done"
    assert job["result"]["row_count"] == 3
    assert job["duration_ms"] >= 300
    [entry] = _history(api)
    assert (entry["sql"], entry["status"], entry["result"]) == (ALTER, "ok", "3 linhas")
    assert entry["duration_ms"] >= 300
    assert [j["job_id"] for j in api.call("editor.background_list", {"id": cid})["result"]] == [
        job_id
    ]
    assert api.call("editor.background_dismiss", {"job_id": job_id})["result"] is True
    assert api.call("editor.background_get", {"job_id": job_id})["error"]["code"] == "unknown_job"


def test_background_command_that_fails_keeps_the_database_message(server: Server) -> None:
    """Terminou com erro, com a mensagem do banco."""
    api = BridgeApi()
    cid = _connect(api)
    server.failure = DbAccessError(ErrorKind.QUERY_FAILED, "1205 Lock wait timeout exceeded")
    job_id = _run(api, cid, ALTER)["background"]["job_id"]
    server.release.set()
    job = _finished(api, job_id)
    assert job["state"] == "failed"
    assert job["result"]["error"]["detail"] == "1205 Lock wait timeout exceeded"
    [entry] = _history(api)
    assert entry["status"] == "error"


def test_stop_kills_the_query_of_the_right_session(server: Server) -> None:
    """KILL QUERY na sessão do comando; o editor segue usável em outra."""
    api = BridgeApi()
    cid = _connect(api)
    job_id = _run(api, cid, ALTER)["background"]["job_id"]
    stuck = _session_of(server, ALTER)
    other = _run(api, cid, "SELECT 1")
    assert other["background"] is None
    assert _session_of(server, "SELECT 1") is not stuck
    # o Parar da barra do editor não alcança o que está em segundo plano
    assert api.call("editor.cancel", {"id": cid})["result"]["sent"] == 0
    assert api.call("editor.background_cancel", {"job_id": job_id})["result"]["sent"] == 1
    job = _finished(api, job_id)
    assert server.kills == [f"KILL QUERY {stuck.backend_pid}"]
    assert job["state"] == "stopped"
    assert stuck.closed
    [entry] = _history(api)
    assert entry["result"].startswith("cancelled")


def test_disconnect_and_keepalive_leave_the_background_command_alone(server: Server) -> None:
    """desligar não derruba o comando, não trava e a sessão é fechada no fim."""
    api = BridgeApi()
    cid = _connect(api)
    job_id = _run(api, cid, ALTER)["background"]["job_id"]
    session = _session_of(server, ALTER)
    live_connections().keepalive(time.monotonic() + 10_000)
    started = time.monotonic()
    assert api.call("connections.close", {"id": cid})["ok"]
    assert time.monotonic() - started < 2
    assert (session.closed, session.pings) == (False, 0)
    server.release.set()
    assert _finished(api, job_id)["state"] == "done"
    assert session.closed
    assert len(_history(api)) == 1


def test_fast_write_is_answered_as_before(server: Server) -> None:
    """dentro do limite nada vai para segundo plano; a sessão continua no editor."""
    api = BridgeApi()
    cid = _connect(api)
    run = _run(api, cid, "UPDATE t SET a = 1")
    assert run["background"] is None
    assert run["results"][0]["row_count"] == 3
    again = _run(api, cid, "UPDATE t SET a = 1")
    assert again["background"] is None
    assert len(_session_of(server, "UPDATE t SET a = 1").ran) == 2
    assert len(_history(api)) == 2


def test_slow_select_stays_in_the_foreground(server: Server) -> None:
    """quem corta SELECT é o servidor; o cliente mantém o tempo limite."""
    api = BridgeApi()
    cid = _connect(api)
    server.slow = {"SELECT 9"}
    threading.Timer(0.4, server.release.set).start()
    run = _run(api, cid, "UPDATE t SET a = 1", "SELECT 9")
    assert run["background"] is None
    assert _session_of(server, "SELECT 9").unbounded == [True, False]


def test_no_limit_never_goes_to_background(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    """com limite 0 nada muda."""
    monkeypatch.setattr("dbcheckup.bridge.commands.editor_timeout_ms", lambda id: 0)
    api = BridgeApi()
    cid = _connect(api)
    threading.Timer(0.3, server.release.set).start()
    run = _run(api, cid, ALTER)
    assert run["background"] is None
    assert background.background_runs().list() == []


def test_finishing_right_at_the_limit_is_logged_once(server: Server) -> None:
    """passou do limite e terminou ao mesmo tempo: um resultado e um registro."""
    api = BridgeApi()
    cid = _connect(api)
    server.slow = {ALTER}
    for attempt in range(8):
        server.release.clear()
        threading.Timer(0.08 + attempt * 0.008, server.release.set).start()
        notice = _run(api, cid, ALTER)["background"]
        if notice is not None:
            _finished(api, notice["job_id"])
        assert len(_history(api)) == attempt + 1


def test_findings_write_on_mysql_waits_for_the_end_and_can_be_stopped(server: Server) -> None:
    """Executar de achado que escreve espera o fim real; Parar pelo run_id."""
    api = BridgeApi()
    cid = _connect(api)
    answer: dict[str, Any] = {}

    def run() -> None:
        answer.update(
            api.call(
                "findings.run",
                {
                    "id": cid,
                    "statements": [ALTER, "DROP TABLE z"],
                    "confirmed": True,
                    "run_id": "r1",
                },
            )
        )

    thread = threading.Thread(target=run)
    thread.start()
    _wait(lambda: any(ALTER in s.ran for s in server.sessions))
    session = _session_of(server, ALTER)
    assert session.unbounded[-1] is True
    assert api.call("commands.cancel", {"run_id": "r1"})["result"]["sent"] == 1
    thread.join(5)
    result = answer["result"]
    assert server.kills == [f"KILL QUERY {session.backend_pid}"]
    assert result["results"][0]["error"]["code"] == "cancelled"
    assert "DROP TABLE z" not in session.ran
    assert api.call("commands.cancel", {"run_id": "r1"})["result"]["sent"] == 0


def test_intervention_on_mysql_waits_for_the_end_and_can_be_stopped(server: Server) -> None:
    """intervenção no MySQL sem tempo limite do cliente, com Parar."""
    api = BridgeApi()
    cid = _connect(api)
    args = {"id": cid, "intervention": "mysql.tables.analyze"}
    params = {"schema": "shop", "table": "products"}
    preview = api.call("interventions.preview", {**args, "params": params})
    assert preview["ok"], preview
    sql = preview["result"]["sql"].rstrip(";")
    server.slow = {sql, preview["result"]["sql"]}
    answer: dict[str, Any] = {}

    def run() -> None:
        answer.update(
            api.call(
                "interventions.run", {**args, "params": params, "confirmed": True, "run_id": "r2"}
            )
        )

    thread = threading.Thread(target=run)
    thread.start()
    _wait(lambda: any(set(s.ran) & server.slow for s in server.sessions))
    session = next(s for s in server.sessions if set(s.ran) & server.slow)
    assert session.unbounded[-1] is True
    assert api.call("commands.cancel", {"run_id": "r2"})["result"]["sent"] == 1
    thread.join(5)
    assert answer["error"]["code"] == "cancelled"
    assert server.kills == [f"KILL QUERY {session.backend_pid}"]
