"""Servidor contra o ambiente de teste: limites, uso e pico de conexões."""

from __future__ import annotations

from typing import Any

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from dbcheckup.server import read_server
from testenv.settings import SampleDatabase


def _session(db: SampleDatabase) -> Session:
    return open_session(
        ConnectionParams(
            engine="postgresql" if db.engine == "postgresql" else "mysql",
            host=db.host,
            port=db.port,
            username=db.user,
            password=db.password,
            database=db.database,
        )
    )


def _limits(info: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {lim["name"]: lim for lim in info["limits"]}


def test_postgres_limits_usage_and_peak_note(pg_db: SampleDatabase) -> None:
    session = _session(pg_db)
    try:
        info = read_server(session)
    finally:
        session.close()
    limits = _limits(info)  # type: ignore[arg-type]
    assert {"statement_timeout", "idle_in_transaction_session_timeout", "max_connections"} <= set(
        limits
    )
    assert limits["max_connections"]["value"] == 100
    assert limits["max_connections"]["needs_restart"] is True
    assert limits["idle_in_transaction_session_timeout"]["unlimited"] is True
    usage = info["connections"]
    assert usage["max"] == 100
    assert (usage["current"] or 0) >= 1
    assert usage["peak_source"] == "none"
    assert usage["peak_note"] == "no_history"
    assert info["overrides_readable"] is True


def test_mysql_limits_usage_and_server_peak(mysql_db: SampleDatabase) -> None:
    session = _session(mysql_db)
    try:
        info = read_server(session)
    finally:
        session.close()
    limits = _limits(info)  # type: ignore[arg-type]
    assert {
        "wait_timeout",
        "interactive_timeout",
        "max_execution_time",
        "net_read_timeout",
        "net_write_timeout",
        "lock_wait_timeout",
        "innodb_lock_wait_timeout",
        "max_connections",
    } <= set(limits)
    assert limits["wait_timeout"]["value"] == 28800
    assert limits["max_execution_time"]["unit"] == "ms"
    usage = info["connections"]
    assert usage["max"]
    assert (usage["current"] or 0) >= 1
    assert usage["peak_source"] == "server"
    assert (usage["peak"] or 0) >= 1
    assert usage["peak_at"]
    assert info["started_at"]


def test_bridge_shows_the_servers_statement_timeout_not_the_apps(pg_db: SampleDatabase) -> None:
    """A sessão de leitura do app impõe 15 s; a aba precisa mostrar o do servidor."""
    api = BridgeApi()
    form = {
        "name": "Servidor",
        "engine": "postgresql",
        "host": pg_db.host,
        "port": pg_db.port,
        "username": pg_db.user,
        "database": pg_db.database,
    }
    cid = int(
        api.call("connections.create", {"connection": form, "password": pg_db.password})["result"][
            "id"
        ]
    )
    res = api.call("server.info", {"id": cid})
    assert res["ok"] is True, res
    limits = {lim["name"]: lim for lim in res["result"]["server"]["limits"]}
    assert limits["statement_timeout"]["value"] == 0
    assert limits["statement_timeout"]["session_override"] is False
