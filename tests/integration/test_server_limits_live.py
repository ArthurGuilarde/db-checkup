"""Editar os limites do servidor contra o ambiente de teste, mudando e restaurando."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from dbcheckup.server import read_server
from testenv.settings import SampleDatabase

MYSQL_ROOT = "root"


def _session(
    db: SampleDatabase,
    user: str | None = None,
    *,
    read_only: bool = False,
    inherit_timeouts: bool = False,
) -> Session:
    return open_session(
        ConnectionParams(
            engine=db.engine,  # type: ignore[arg-type]
            host=db.host,
            port=db.port,
            username=user or db.user,
            password=db.password,
            database=db.database,
            read_only=read_only,
            inherit_timeouts=inherit_timeouts,
        )
    )


def _connection(api: BridgeApi, db: SampleDatabase, user: str | None = None) -> int:
    form = {
        "name": f"Limites {user or db.user}",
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


def _limit(db: SampleDatabase, name: str, user: str | None = None) -> int | None:
    session = _session(db, user, read_only=True, inherit_timeouts=True)
    try:
        info = read_server(session)
    finally:
        session.close()
    return next(lim["value"] for lim in info["limits"] if lim["name"] == name)


@pytest.fixture
def pg_restore(pg_db: SampleDatabase) -> Iterator[SampleDatabase]:
    yield pg_db
    session = _session(pg_db)
    try:
        for name in ("statement_timeout", "idle_in_transaction_session_timeout", "max_connections"):
            session.fetch_all(f"ALTER SYSTEM RESET {name}")
        session.fetch_all("SELECT pg_reload_conf()")
    finally:
        session.close()


@pytest.fixture
def mysql_restore(mysql_db: SampleDatabase) -> Iterator[SampleDatabase]:
    yield mysql_db
    session = _session(mysql_db, MYSQL_ROOT)
    try:
        for name in ("wait_timeout", "max_execution_time"):
            session.fetch_all(f"SET PERSIST {name} = DEFAULT")
    finally:
        session.close()


def test_postgres_changes_and_restores_a_limit(pg_restore: SampleDatabase) -> None:
    api = BridgeApi()
    cid = _connection(api, pg_restore)
    before = _limit(pg_restore, "statement_timeout")
    res = api.call(
        "interventions.run",
        {
            "id": cid,
            "intervention": "postgresql.server.set_statement_timeout",
            "params": {"value": 45000},
            "confirmed": True,
        },
    )
    assert res["ok"] is True, res
    change = res["result"]["change"]
    assert (change["before"], change["after"]) == (str(before), "45000")
    assert [s["sql"] for s in res["result"]["steps"]] == [
        "ALTER SYSTEM SET statement_timeout = 45000",
        "SELECT pg_reload_conf()",
    ]
    assert _limit(pg_restore, "statement_timeout") == 45000
    reset = api.call(
        "interventions.run",
        {
            "id": cid,
            "intervention": "postgresql.server.reset_statement_timeout",
            "confirmed": True,
        },
    )
    assert reset["result"]["change"]["after"] == str(before)
    assert _limit(pg_restore, "statement_timeout") == before


def test_postgres_max_connections_is_saved_but_waits_for_restart(
    pg_restore: SampleDatabase,
) -> None:
    api = BridgeApi()
    cid = _connection(api, pg_restore)
    res = api.call(
        "interventions.run",
        {
            "id": cid,
            "intervention": "postgresql.server.set_max_connections",
            "params": {"value": 150},
            "confirmed": True,
        },
    )
    assert res["ok"] is True, res
    change = res["result"]["change"]
    assert (change["before"], change["after"], change["pending_restart"]) == ("100", "100", True)
    session = _session(pg_restore, read_only=True, inherit_timeouts=True)
    try:
        info = read_server(session)
    finally:
        session.close()
    limit = next(lim for lim in info["limits"] if lim["name"] == "max_connections")
    assert (limit["value"], limit["pending_restart"]) == (100, True)


def test_postgres_user_without_privilege_gets_the_database_error(
    pg_restore: SampleDatabase,
) -> None:
    api = BridgeApi()
    cid = _connection(api, pg_restore, user="dbcheckup_monitor")
    res = api.call(
        "interventions.run",
        {
            "id": cid,
            "intervention": "postgresql.server.set_statement_timeout",
            "params": {"value": 1000},
            "confirmed": True,
        },
    )
    assert res["ok"] is False
    assert res["error"]["code"] == "permission_denied"
    assert _limit(pg_restore, "statement_timeout") != 1000


def test_mysql_changes_and_restores_a_limit(mysql_restore: SampleDatabase) -> None:
    api = BridgeApi()
    cid = _connection(api, mysql_restore, MYSQL_ROOT)
    before = _limit(mysql_restore, "wait_timeout", MYSQL_ROOT)
    res = api.call(
        "interventions.run",
        {
            "id": cid,
            "intervention": "mysql.server.set_wait_timeout",
            "params": {"value": 777},
            "confirmed": True,
        },
    )
    assert res["ok"] is True, res
    change = res["result"]["change"]
    assert (change["before"], change["after"]) == (str(before), "777")
    assert _limit(mysql_restore, "wait_timeout", MYSQL_ROOT) == 777
    reset = api.call(
        "interventions.run",
        {"id": cid, "intervention": "mysql.server.reset_wait_timeout", "confirmed": True},
    )
    assert reset["result"]["change"]["after"] == "28800"
    assert _limit(mysql_restore, "wait_timeout", MYSQL_ROOT) == 28800


def test_mysql_user_without_privilege_gets_the_database_error(
    mysql_restore: SampleDatabase,
) -> None:
    api = BridgeApi()
    cid = _connection(api, mysql_restore)
    res = api.call(
        "interventions.run",
        {
            "id": cid,
            "intervention": "mysql.server.set_max_execution_time",
            "params": {"value": 1000},
            "confirmed": True,
        },
    )
    assert res["ok"] is False
    assert res["error"]["code"] in ("permission_denied", "query_failed")
