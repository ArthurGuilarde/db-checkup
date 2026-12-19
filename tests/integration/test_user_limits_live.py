"""Editar limites por usuário contra o ambiente de teste, com um usuário de teste."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from dbcheckup.server import read_server, read_user_limits
from testenv.settings import SampleDatabase

ROLE = "dbcheckup_userlimit"
MYSQL_ROOT = "root"


def _session(db: SampleDatabase, user: str | None = None, *, read_only: bool = False) -> Session:
    return open_session(
        ConnectionParams(
            engine=db.engine,  # type: ignore[arg-type]
            host=db.host,
            port=db.port,
            username=user or db.user,
            password=db.password,
            database=db.database,
            read_only=read_only,
            inherit_timeouts=True,
        )
    )


def _connection(api: BridgeApi, db: SampleDatabase, user: str | None = None) -> int:
    form = {
        "name": f"Usuário {user or db.user}",
        "engine": db.engine,
        "host": db.host,
        "port": db.port,
        "username": user or db.user,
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


@pytest.fixture
def pg_role(pg_db: SampleDatabase) -> Iterator[SampleDatabase]:
    admin = _session(pg_db)
    try:
        admin.fetch_all(f'DROP ROLE IF EXISTS "{ROLE}"')
        admin.fetch_all(f'CREATE ROLE "{ROLE}" NOLOGIN')
    finally:
        admin.close()
    yield pg_db
    admin = _session(pg_db)
    try:
        admin.fetch_all(f'DROP ROLE IF EXISTS "{ROLE}"')
    finally:
        admin.close()


@pytest.fixture
def mysql_account(mysql_db: SampleDatabase) -> Iterator[SampleDatabase]:
    admin = _session(mysql_db, MYSQL_ROOT)
    try:
        admin.fetch_all(f"DROP USER IF EXISTS '{ROLE}'@'%'")
        admin.fetch_all(f"CREATE USER '{ROLE}'@'%' IDENTIFIED BY 'x'")
    finally:
        admin.close()
    yield mysql_db
    admin = _session(mysql_db, MYSQL_ROOT)
    try:
        admin.fetch_all(f"DROP USER IF EXISTS '{ROLE}'@'%'")
    finally:
        admin.close()


def _run(api: BridgeApi, cid: int, intervention: str, params: dict[str, object]) -> dict:  # type: ignore[type-arg]
    return api.call(
        "interventions.run",
        {"id": cid, "intervention": intervention, "params": params, "confirmed": True},
    )


def test_postgres_role_limits_set_show_in_server_tab_and_reset(pg_role: SampleDatabase) -> None:
    """Limites de um papel no PostgreSQL: definir, ver na aba Servidor e voltar ao padrão."""
    api = BridgeApi()
    cid = _connection(api, pg_role)
    res = _run(api, cid, "postgresql.user.set_statement_timeout", {"role": ROLE, "value": 7000})
    assert res["ok"] is True, res
    assert res["result"]["change"]["scope"] == "user"
    assert (res["result"]["change"]["before"], res["result"]["change"]["after"]) == ("", "7000")
    res = _run(api, cid, "postgresql.user.set_connection_limit", {"role": ROLE, "value": 3})
    assert res["ok"] is True, res
    reader = _session(pg_role, read_only=True)
    try:
        info = read_user_limits(reader, ROLE)
        overrides = read_server(reader)["overrides"]
    finally:
        reader.close()
    limits = {lim["name"]: lim for lim in info["limits"]}
    assert limits["statement_timeout"]["user_value"] == "7000"
    assert limits["connection_limit"]["user_value"] == "3"
    mine = {(o["name"], o["value"]) for o in overrides if o["role"] == ROLE}
    assert ("statement_timeout", "7000") in mine
    assert ("connection_limit", "3") in mine
    for name in ("statement_timeout", "connection_limit"):
        reset = _run(api, cid, f"postgresql.user.reset_{name}", {"role": ROLE})
        assert reset["ok"] is True, reset
        assert reset["result"]["change"]["after"] == ""
    reader = _session(pg_role, read_only=True)
    try:
        after = read_user_limits(reader, ROLE)
    finally:
        reader.close()
    assert all(lim["user_value"] is None for lim in after["limits"])


def test_postgres_error_is_explained(pg_role: SampleDatabase) -> None:
    api = BridgeApi()
    cid = _connection(api, pg_role)
    res = _run(
        api,
        cid,
        "postgresql.user.set_statement_timeout",
        {"role": "nao_existe_userlimit", "value": 1},
    )
    assert res["ok"] is False
    assert res["error"]["details"]["failed_sql"].startswith("ALTER ROLE")
    assert res["error"]["details"]["detail"]


def test_mysql_account_limits_set_and_reset(mysql_account: SampleDatabase) -> None:
    """Limites de uma conta no MySQL: definir e voltar ao padrão."""
    api = BridgeApi()
    cid = _connection(api, mysql_account, MYSQL_ROOT)
    params: dict[str, object] = {"user": ROLE, "host": "%"}
    res = _run(api, cid, "mysql.user.set_max_user_connections", {**params, "value": 4})
    assert res["ok"] is True, res
    assert (res["result"]["change"]["before"], res["result"]["change"]["after"]) == ("", "4")
    res = _run(api, cid, "mysql.user.set_max_queries_per_hour", {**params, "value": 1000})
    assert res["ok"] is True, res
    reader = _session(mysql_account, MYSQL_ROOT, read_only=True)
    try:
        info = read_user_limits(reader, ROLE, "%")
        overrides = read_server(reader)["overrides"]
    finally:
        reader.close()
    limits = {lim["name"]: lim for lim in info["limits"]}
    assert limits["max_user_connections"]["user_value"] == "4"
    assert limits["max_queries_per_hour"]["user_value"] == "1000"
    assert ("max_user_connections", "4") in {
        (o["name"], o["value"]) for o in overrides if o["role"] == f"{ROLE}@%"
    }
    for name in ("max_user_connections", "max_queries_per_hour"):
        reset = _run(api, cid, f"mysql.user.reset_{name}", params)
        assert reset["ok"] is True, reset
        assert reset["result"]["change"]["after"] == ""
