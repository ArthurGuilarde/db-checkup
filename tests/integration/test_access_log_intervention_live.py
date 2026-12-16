"""Ligar o log de acesso no PostgreSQL 17 e no MySQL 8 do ambiente de teste.

Cada teste devolve o servidor como estava: log_connections desligado (PG) e general log
desligado com log_output = FILE (MySQL).
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from testenv.settings import SampleDatabase

MYSQL_ROOT = "root"  # o compose cria root com a mesma senha de teste


def _session(db: SampleDatabase, user: str | None = None) -> Session:
    return open_session(
        ConnectionParams(
            engine=db.engine,  # type: ignore[arg-type]
            host=db.host,
            port=db.port,
            username=user or db.user,
            password=db.password,
            database=db.database,
            read_only=False,
        )
    )


def _connection(api: BridgeApi, db: SampleDatabase, user: str | None = None) -> int:
    form = {
        "name": f"Teste {user or db.user}",
        "engine": db.engine,
        "host": db.host,
        "port": db.port,
        "username": user or db.user,
        "database": db.database,
    }
    res = api.call("connections.create", {"connection": form, "password": db.password})
    cid = int(res["result"]["id"])
    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    assert api.call("connections.open", {"id": cid})["ok"] is True
    return cid


@pytest.fixture
def pg_restore(pg_db: SampleDatabase) -> Iterator[SampleDatabase]:
    yield pg_db
    session = _session(pg_db)
    try:
        session.fetch_all("ALTER SYSTEM RESET log_connections")
        session.fetch_all("SELECT pg_reload_conf()")
    finally:
        session.close()


@pytest.fixture
def mysql_restore(mysql_db: SampleDatabase) -> Iterator[SampleDatabase]:
    yield mysql_db
    session = _session(mysql_db, MYSQL_ROOT)
    try:
        session.fetch_all("SET GLOBAL general_log = 'OFF'")
        session.fetch_all("SET GLOBAL log_output = 'FILE'")
    finally:
        session.close()


def test_postgres_turns_log_connections_on(pg_restore: SampleDatabase) -> None:
    api = BridgeApi()
    cid = _connection(api, pg_restore)
    try:
        before = api.call("logs.access", {"id": cid})["result"]["access_log"]
        assert before["enabled"] is False
        res = api.call(
            "interventions.run",
            {"id": cid, "intervention": "postgresql.logs.enable_connections", "confirmed": True},
        )
        assert res["ok"] is True, res
        assert res["result"]["result"] == "True"
        # vale para as conexões novas, sem reiniciar nem reconectar no app: a sessão de leitura
        # das abas é reaberta depois da intervenção
        after = api.call("logs.access", {"id": cid})["result"]["access_log"]
        assert after["enabled"] is True
        assert after["settings"]["log_connections"] == "on"
    finally:
        api.call("connections.close", {"id": cid})


def test_mysql_turns_the_general_log_on(mysql_restore: SampleDatabase) -> None:
    api = BridgeApi()
    cid = _connection(api, mysql_restore, MYSQL_ROOT)
    try:
        assert api.call("logs.access", {"id": cid})["result"]["access_log"]["enabled"] is False
        res = api.call(
            "interventions.run",
            {"id": cid, "intervention": "mysql.logs.enable_general_log", "confirmed": True},
        )
        assert res["ok"] is True, res
        log = api.call("logs.access", {"id": cid})["result"]["access_log"]
        assert log["enabled"] is True
        assert log["readable"] is True
        assert log["settings"]["log_output"] == "TABLE"
    finally:
        api.call("connections.close", {"id": cid})


def test_mysql_without_privilege_is_refused_and_logged(mysql_restore: SampleDatabase) -> None:
    api = BridgeApi()
    cid = _connection(api, mysql_restore)
    try:
        res = api.call(
            "interventions.run",
            {"id": cid, "intervention": "mysql.logs.enable_general_log", "confirmed": True},
        )
        assert res["ok"] is False
        assert res["error"]["code"] == "permission_denied"
        assert api.call("interventions.log", {"id": cid})["result"][0]["status"] == "error"
    finally:
        api.call("connections.close", {"id": cid})
