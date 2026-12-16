"""Cancelar consulta e encerrar sessão no PostgreSQL 17 e no MySQL 8 do testenv."""

from __future__ import annotations

import threading
import time
from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, DbAccessError, Session, open_session
from dbcheckup.dbaccess.base import forget_own_session
from dbcheckup.live import live_connections
from testenv.settings import SampleDatabase


def _session(db: SampleDatabase, *, other_program: bool = True) -> Session:
    """Sessão de teste. Aberta neste processo ela contaria como "do app"; `other_program` tira a
    anotação, como se fosse de outro programa."""
    session = open_session(
        ConnectionParams(
            engine=db.engine,  # type: ignore[arg-type]
            host=db.host,
            port=db.port,
            username=db.user,
            password=db.password,
            database=db.database,
            statement_timeout_ms=60_000,
        )
    )
    if other_program:
        forget_own_session(session)
    return session


def _connection(api: BridgeApi, db: SampleDatabase) -> int:
    form = {
        "name": "Teste",
        "engine": db.engine,
        "host": db.host,
        "port": db.port,
        "username": db.user,
        "database": db.database,
    }
    cid = int(
        api.call("connections.create", {"connection": form, "password": db.password})["result"][
            "id"
        ]
    )
    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    assert api.call("connections.open", {"id": cid})["ok"] is True
    return cid


def _sleep_sql(db: SampleDatabase) -> str:
    return "SELECT pg_sleep(30)" if db.engine == "postgresql" else "SELECT SLEEP(30)"


def _run(api: BridgeApi, cid: int, action: str, pid: int, engine: str) -> dict[str, Any]:
    return api.call(
        "interventions.run",
        {
            "id": cid,
            "intervention": f"{engine}.sessions.{action}",
            "params": {"pid": pid},
            "confirmed": True,
        },
    )


def _wait_running(api: BridgeApi, cid: int, pid: int) -> dict[str, Any]:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        sessions: list[dict[str, Any]] = api.call("clients.list", {"id": cid})["result"]["clients"][
            "sessions"
        ]
        row = next((s for s in sessions if s["pid"] == pid), None)
        if row and row["state"] == "active" and "SLEEP" in row["query"].upper():
            return row
        time.sleep(0.1)
    raise AssertionError("a consulta de teste não apareceu rodando")


def test_cancel_stops_the_query_and_keeps_the_session(any_db: SampleDatabase) -> None:
    api = BridgeApi()
    cid = _connection(api, any_db)
    victim = _session(any_db)
    pid = int(getattr(victim, "backend_pid"))  # noqa: B009
    outcome: dict[str, Any] = {}

    def sleep() -> None:
        started = time.monotonic()
        try:
            victim.fetch_all(_sleep_sql(any_db))
            outcome["error"] = None
        except DbAccessError as exc:
            outcome["error"] = exc.kind
        outcome["seconds"] = time.monotonic() - started

    worker = threading.Thread(target=sleep)
    worker.start()
    try:
        row = _wait_running(api, cid, pid)
        assert row["own"] is False
        res = _run(api, cid, "cancel", pid, any_db.engine)
        assert res["ok"] is True, res
        worker.join(10)
        assert outcome["seconds"] < 10
        if any_db.engine == "postgresql":
            assert outcome["error"] is not None
            assert res["result"]["result"] == "True"
        # a sessão continua conectada
        assert victim.fetch_all("SELECT 1")[0][0] == 1
        log = api.call("interventions.log", {"id": cid})["result"][0]
        assert log["intervention_id"] == f"{any_db.engine}.sessions.cancel"
        assert log["status"] == "ok"
    finally:
        worker.join(30)
        victim.close()
        api.call("connections.close", {"id": cid})


def test_terminate_disconnects_the_session(any_db: SampleDatabase) -> None:
    api = BridgeApi()
    cid = _connection(api, any_db)
    victim = _session(any_db)
    pid = int(getattr(victim, "backend_pid"))  # noqa: B009
    try:
        res = _run(api, cid, "terminate", pid, any_db.engine)
        assert res["ok"] is True, res
        with pytest.raises(DbAccessError) as err:
            victim.fetch_all("SELECT 1")
        assert err.value.kind == "connection_lost"
        sessions = api.call("clients.list", {"id": cid})["result"]["clients"]["sessions"]
        assert pid not in [s["pid"] for s in sessions]
        # de novo, com a sessão já fora: o PostgreSQL devolve false, o MySQL dá erro
        again = _run(api, cid, "terminate", pid, any_db.engine)
        if any_db.engine == "postgresql":
            assert again["ok"] is True
            assert again["result"]["result"] == "False"
        else:
            assert again["ok"] is False
            assert api.call("interventions.log", {"id": cid})["result"][0]["status"] == "error"
    finally:
        victim.close()
        api.call("connections.close", {"id": cid})


def test_own_sessions_are_marked_and_refused(any_db: SampleDatabase) -> None:
    api = BridgeApi()
    cid = _connection(api, any_db)
    try:
        sessions = api.call("clients.list", {"id": cid})["result"]["clients"]["sessions"]
        live = live_connections().get(cid)
        assert live is not None
        assert live.backend_pid is not None
        # a sessão de leitura das abas não aparece; outras do app (amostragem) vêm marcadas
        assert live.backend_pid not in [s["pid"] for s in sessions]
        res = _run(api, cid, "terminate", live.backend_pid, any_db.engine)
        assert res["error"]["code"] == "own_session"
        extra = _session(any_db, other_program=False)
        try:
            pid = int(getattr(extra, "backend_pid"))  # noqa: B009
            rows = api.call("clients.list", {"id": cid})["result"]["clients"]["sessions"]
            assert next(s for s in rows if s["pid"] == pid)["own"] is True
        finally:
            extra.close()
    finally:
        api.call("connections.close", {"id": cid})
