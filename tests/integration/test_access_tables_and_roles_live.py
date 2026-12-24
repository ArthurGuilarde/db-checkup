"""Várias tabelas de uma vez e roles do administrador, objetos `multi_`."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, DbAccessError, Session, open_session
from testenv.settings import SampleDatabase

ANA = "multi_ana"
GESTOR = "multi_gestor"
GROUP = "multi_grupo"
PODER = "multi_poder"
A, B = "multi_a", "multi_b"
PASSWORD = "multipass"


def _session(db: SampleDatabase, *, read_only: bool = False) -> Session:
    return open_session(
        ConnectionParams(
            engine=db.engine,  # type: ignore[arg-type]
            host=db.host,
            port=db.port,
            username=db.user,
            password=db.password,
            database=db.database,
            read_only=read_only,
            inherit_timeouts=True,
        )
    )


def _exec(db: SampleDatabase, *statements: str) -> None:
    admin = _session(db)
    try:
        for sql in statements:
            admin.fetch_all(sql)
    finally:
        admin.close()


def _reads(db: SampleDatabase, table: str) -> bool:
    try:
        session = _session(replace(db, user=ANA, password=PASSWORD))
    except DbAccessError:
        return False
    try:
        session.fetch_all(f"SELECT * FROM {table}")
        return True
    except DbAccessError:
        return False
    finally:
        session.close()


def _connection(api: BridgeApi, db: SampleDatabase) -> int:
    form = {
        "name": "tabelas",
        "engine": db.engine,
        "host": db.host,
        "port": db.port,
        "username": db.user,
        "database": db.database,
    }
    made = api.call("connections.create", {"connection": form, "password": db.password})
    cid = int(made["result"]["id"])
    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    assert api.call("connections.open", {"id": cid})["ok"] is True
    return cid


def _call(api: BridgeApi, cid: int, intervention: str, params: dict[str, Any]) -> dict[str, Any]:
    return api.call(
        "interventions.run",
        {"id": cid, "intervention": intervention, "params": params, "confirmed": True},
    )


def _run(api: BridgeApi, cid: int, intervention: str, params: dict[str, Any]) -> dict[str, Any]:
    res = _call(api, cid, intervention, params)
    assert res["ok"] is True, res
    return res["result"]  # type: ignore[no-any-return]


def _clean_pg(db: SampleDatabase) -> None:
    _exec(db, *(f"DROP SCHEMA IF EXISTS {s} CASCADE" for s in (A, B)), f"DROP ROLE IF EXISTS {ANA}")


@pytest.fixture
def pg_env(pg_db: SampleDatabase) -> Iterator[SampleDatabase]:
    _clean_pg(pg_db)
    _exec(
        pg_db,
        f"CREATE ROLE {ANA} LOGIN PASSWORD '{PASSWORD}'",
        *(f"CREATE SCHEMA {s}" for s in (A, B)),
        *(f"CREATE TABLE {s}.t{n} (id int)" for s in (A, B) for n in (1, 2)),
    )
    yield pg_db
    _clean_pg(pg_db)


def test_postgres_many_tables_in_two_schemas(pg_env: SampleDatabase) -> None:
    """uma execução cobre as tabelas; o erro de uma não para as outras."""
    api = BridgeApi()
    cid = _connection(api, pg_env)
    names = api.call("schema.names", {"id": cid})["result"]["names"]["schemas"]
    assert {A, B} <= {s["name"] for s in names}
    params = {
        "tables": [[A, "t1"], [A, "nao_existe"], [B, "t1"]],
        "privs": ["SELECT"],
        "grantee": ANA,
        "with_usage": True,
    }
    done = _run(api, cid, "postgresql.access.grant_tables", params)
    assert len(done["steps"]) == 5  # 2 USAGE e 3 tabelas
    assert [bool(s.get("error")) for s in done["steps"]] == [False, False, False, True, False]
    assert _reads(pg_env, f"{A}.t1")
    assert _reads(pg_env, f"{B}.t1")
    assert not _reads(pg_env, f"{A}.t2")
    del params["with_usage"]
    _run(api, cid, "postgresql.access.revoke_tables", {**params, "tables": [[A, "t1"]]})
    assert not _reads(pg_env, f"{A}.t1")
    assert _reads(pg_env, f"{B}.t1")


def _clean_mysql(db: SampleDatabase) -> None:
    _exec(
        db,
        *(f"DROP DATABASE IF EXISTS {d}" for d in (A, B)),
        f"DROP USER IF EXISTS {ANA}@'%', {GESTOR}@'%'",
        f"DROP ROLE IF EXISTS {GROUP}, {PODER}",
    )


@pytest.fixture
def mysql_env(mysql_db: SampleDatabase) -> Iterator[SampleDatabase]:
    root = replace(mysql_db, user="root", password="dbcheckup")
    _clean_mysql(root)
    _exec(
        root,
        *(f"CREATE DATABASE {d}" for d in (A, B)),
        *(f"CREATE TABLE {d}.t{n} (id INT PRIMARY KEY)" for d in (A, B) for n in (1, 2)),
        f"CREATE USER {ANA}@'%' IDENTIFIED BY '{PASSWORD}'",
        f"CREATE USER {GESTOR}@'%' IDENTIFIED BY '{PASSWORD}'",
        f"CREATE ROLE {GROUP}, {PODER}",
        f"GRANT CREATE USER ON *.* TO {GESTOR}@'%' WITH GRANT OPTION",
    )
    yield root
    _clean_mysql(root)


def test_mysql_many_tables_in_two_databases(mysql_env: SampleDatabase) -> None:
    api = BridgeApi()
    cid = _connection(api, mysql_env)
    params = {
        "tables": [[A, "t1"], [B, "t2"]],
        "privs": ["SELECT"],
        "user": ANA,
        "host": "%",
    }
    done = _run(api, cid, "mysql.access.grant_tables", params)
    assert len(done["steps"]) == 2
    ana = replace(mysql_env, database=A)
    assert _reads(ana, f"{A}.t1")
    assert _reads(ana, f"{B}.t2")
    assert not _reads(ana, f"{A}.t2")
    _run(api, cid, "mysql.access.revoke_tables", {**params, "tables": [[B, "t2"]]})
    assert _reads(ana, f"{A}.t1")
    assert not _reads(ana, f"{B}.t2")


@pytest.mark.parametrize("how", ["nothing", "role_off", "admin_option"])
def test_mysql_member_needs_role_admin(mysql_env: SampleDatabase, how: str) -> None:
    """sem ROLE_ADMIN o app sabe que falta e o banco recusa; com a role dada
    mas desligada (como no RDS), o app a liga; com WITH ADMIN OPTION no grupo, também funciona."""
    if how == "role_off":
        _exec(
            mysql_env,
            f"GRANT ROLE_ADMIN ON *.* TO {PODER}",
            f"GRANT {PODER} TO {GESTOR}@'%'",
            f"SET DEFAULT ROLE NONE TO {GESTOR}@'%'",
        )
    if how == "admin_option":
        _exec(mysql_env, f"GRANT {GROUP} TO {GESTOR}@'%' WITH ADMIN OPTION")
    api = BridgeApi()
    gestor = replace(mysql_env, user=GESTOR, password=PASSWORD, database="")
    cid = _connection(api, gestor)
    checks = api.call("privileges.check", {"id": cid})["result"]["report"]["checks"]
    allowed = how != "nothing"
    assert checks["role_admin"] is allowed
    res = _call(
        api, cid, "mysql.access.group.add_member", {"group": GROUP, "user": ANA, "host": "%"}
    )
    assert res["ok"] is allowed, res
    if not allowed:
        assert "ROLE_ADMIN" in res["error"]["details"]["detail"]
