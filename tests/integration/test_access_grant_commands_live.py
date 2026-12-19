"""Conceder e revogar permissões contra o ambiente de teste, com objetos `gcmd_`."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, DbAccessError, Session, open_session
from testenv.settings import SampleDatabase

GROUP = "gcmd_group"
MEMBER = "gcmd_member"
SCHEMA = "gcmd_s"
PASSWORD = "gcmdpass"
MYSQL_ROOT = "root"
MY_DB = "gcmd_db"


def _session(
    db: SampleDatabase,
    user: str | None = None,
    password: str | None = None,
    *,
    read_only: bool = False,
) -> Session:
    return open_session(
        ConnectionParams(
            engine=db.engine,  # type: ignore[arg-type]
            host=db.host,
            port=db.port,
            username=user or db.user,
            password=password or db.password,
            database=db.database,
            read_only=read_only,
            inherit_timeouts=True,
        )
    )


def _connection(api: BridgeApi, db: SampleDatabase, user: str | None = None) -> int:
    form = {
        "name": "grant-commands",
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


def _run(api: BridgeApi, cid: int, intervention: str, params: dict[str, object]) -> dict:  # type: ignore[type-arg]
    res = api.call(
        "interventions.run",
        {"id": cid, "intervention": intervention, "params": params, "confirmed": True},
    )
    assert res["ok"] is True, res
    return res["result"]  # type: ignore[no-any-return]


def _can_read(db: SampleDatabase, user: str, password: str, sql: str) -> bool:
    try:
        session = _session(db, user, password)
    except DbAccessError:
        return False
    try:
        session.fetch_all(sql)
        return True
    except DbAccessError:
        return False
    finally:
        session.close()


def _drop_pg(db: SampleDatabase) -> None:
    admin = _session(db)
    try:
        admin.fetch_all(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        for role in (MEMBER, GROUP):
            admin.fetch_all(f'DROP OWNED BY "{role}"') if _role_exists(admin, role) else None
            admin.fetch_all(f'DROP ROLE IF EXISTS "{role}"')
    finally:
        admin.close()


def _role_exists(admin: Session, role: str) -> bool:
    return bool(admin.fetch_all("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)))


@pytest.fixture
def pg_env(pg_db: SampleDatabase) -> Iterator[SampleDatabase]:
    _drop_pg(pg_db)
    admin = _session(pg_db)
    try:
        admin.fetch_all(f'CREATE ROLE "{GROUP}" NOLOGIN')
        admin.fetch_all(f'CREATE ROLE "{MEMBER}" LOGIN PASSWORD \'{PASSWORD}\' IN ROLE "{GROUP}"')
        admin.fetch_all(f'CREATE SCHEMA "{SCHEMA}"')
        admin.fetch_all(f'CREATE TABLE "{SCHEMA}".old_t (id serial PRIMARY KEY, v text)')
        admin.fetch_all(f'GRANT CONNECT ON DATABASE "{pg_db.database}" TO "{GROUP}"')
    finally:
        admin.close()
    yield pg_db
    _drop_pg(pg_db)


def _read(db: SampleDatabase, table: str) -> bool:
    return _can_read(db, MEMBER, PASSWORD, f'SELECT * FROM "{SCHEMA}"."{table}"')


def _create_table(db: SampleDatabase, name: str) -> None:
    admin = _session(db)
    try:
        admin.fetch_all(f'CREATE TABLE "{SCHEMA}"."{name}" (id serial PRIMARY KEY, v text)')
    finally:
        admin.close()


def test_postgres_grant_schema_with_default_privileges_covers_new_tables(
    pg_env: SampleDatabase,
) -> None:
    """No PostgreSQL: tabela nova depois da concessão."""
    api = BridgeApi()
    cid = _connection(api, pg_env)
    assert not _read(pg_env, "old_t")
    _run(
        api,
        cid,
        "postgresql.access.grant_schema",
        {"schema": SCHEMA, "privs": ["USAGE"], "grantee": GROUP},
    )
    done = _run(
        api,
        cid,
        "postgresql.access.grant_all_tables",
        {"schema": SCHEMA, "privs": ["SELECT"], "seq_privs": ["SELECT"], "grantee": GROUP},
    )
    # As permissões lidas antes e depois
    assert done["change"]["scope"] == "grants"
    assert done["change"]["before"] == ""
    assert done["change"]["after"] == "sequences:SELECT, tables:SELECT"
    assert _read(pg_env, "old_t")

    # sem as permissões padrão, a tabela nova NÃO é acessível
    _create_table(pg_env, "new_without_default")
    assert not _read(pg_env, "new_without_default")

    default: dict[str, object] = {
        "owner": pg_env.user,
        "schema": SCHEMA,
        "privs": ["SELECT"],
        "seq_privs": ["SELECT"],
        "grantee": GROUP,
    }
    res = _run(api, cid, "postgresql.access.grant_default", default)
    assert res["change"]["after"] == "sequences:SELECT, tables:SELECT"
    _create_table(pg_env, "new_with_default")
    assert _read(pg_env, "new_with_default")

    # Revogar também as permissões padrão; a próxima tabela nova volta a não ser acessível
    res = _run(api, cid, "postgresql.access.revoke_default", default)
    assert res["change"]["after"] == ""
    _create_table(pg_env, "new_after_revoke_default")
    assert not _read(pg_env, "new_after_revoke_default")

    revoked = _run(
        api,
        cid,
        "postgresql.access.revoke_all_tables",
        {"schema": SCHEMA, "privs": ["ALL"], "seq_privs": ["ALL"], "grantee": GROUP},
    )
    assert revoked["change"]["after"] == ""
    assert not _read(pg_env, "old_t")


def test_postgres_table_and_database_levels(pg_env: SampleDatabase) -> None:
    """Nível de tabela e de banco."""
    api = BridgeApi()
    cid = _connection(api, pg_env)
    _run(
        api,
        cid,
        "postgresql.access.grant_schema",
        {"schema": SCHEMA, "privs": ["USAGE"], "grantee": GROUP},
    )
    res = _run(
        api,
        cid,
        "postgresql.access.grant_table",
        {"schema": SCHEMA, "table": "old_t", "privs": ["SELECT", "INSERT"], "grantee": GROUP},
    )
    assert res["change"]["after"] == "INSERT, SELECT"
    assert _read(pg_env, "old_t")
    res = _run(
        api,
        cid,
        "postgresql.access.revoke_table",
        {"schema": SCHEMA, "table": "old_t", "privs": ["INSERT"], "grantee": GROUP},
    )
    assert (res["change"]["before"], res["change"]["after"]) == ("INSERT, SELECT", "SELECT")
    res = _run(
        api,
        cid,
        "postgresql.access.revoke_database",
        {"database": pg_env.database, "privs": ["CONNECT"], "grantee": GROUP},
    )
    assert res["change"]["before"] == "CONNECT"
    assert res["change"]["after"] == ""


def test_postgres_error_is_explained(pg_env: SampleDatabase) -> None:
    api = BridgeApi()
    cid = _connection(api, pg_env)
    res = api.call(
        "interventions.run",
        {
            "id": cid,
            "intervention": "postgresql.access.grant_schema",
            "params": {"schema": "gcmd_nao_existe", "privs": ["USAGE"], "grantee": GROUP},
            "confirmed": True,
        },
    )
    assert res["ok"] is False
    assert res["error"]["details"]["failed_sql"].startswith("GRANT USAGE ON SCHEMA")


@pytest.fixture
def mysql_env(mysql_db: SampleDatabase) -> Iterator[SampleDatabase]:
    root = replace(mysql_db, user=MYSQL_ROOT, password="dbcheckup")
    admin = _session(root)
    try:
        admin.fetch_all(f"DROP DATABASE IF EXISTS `{MY_DB}`")
        admin.fetch_all(f"DROP USER IF EXISTS '{MEMBER}'@'%'")
        admin.fetch_all(f"CREATE DATABASE `{MY_DB}`")
        admin.fetch_all(f"CREATE TABLE `{MY_DB}`.old_t (id INT PRIMARY KEY)")
        admin.fetch_all(f"CREATE USER '{MEMBER}'@'%' IDENTIFIED BY '{PASSWORD}'")
    finally:
        admin.close()
    yield mysql_db
    admin = _session(root)
    try:
        admin.fetch_all(f"DROP DATABASE IF EXISTS `{MY_DB}`")
        admin.fetch_all(f"DROP USER IF EXISTS '{MEMBER}'@'%'")
    finally:
        admin.close()


def test_mysql_database_level_covers_tables_created_later(mysql_env: SampleDatabase) -> None:
    """No MySQL."""
    api = BridgeApi()
    cid = _connection(api, mysql_env)
    who = {"user": MEMBER, "host": "%"}
    res = _run(
        api, cid, "mysql.access.grant_database", {"database": MY_DB, "privs": ["SELECT"], **who}
    )
    assert res["change"]["scope"] == "grants"
    assert (res["change"]["before"], res["change"]["after"]) == ("", "SELECT")
    root = replace(mysql_env, user=MYSQL_ROOT, password="dbcheckup")
    admin = _session(root)
    try:
        admin.fetch_all(f"CREATE TABLE `{MY_DB}`.new_t (id INT PRIMARY KEY)")
    finally:
        admin.close()
    assert _can_read(
        replace(mysql_env, database=MY_DB), MEMBER, PASSWORD, f"SELECT * FROM `{MY_DB}`.new_t"
    )
    assert _can_read(
        replace(mysql_env, database=MY_DB), MEMBER, PASSWORD, f"SELECT * FROM `{MY_DB}`.old_t"
    )
    # tabela: grava só numa tabela
    res = _run(
        api,
        cid,
        "mysql.access.grant_table",
        {"database": MY_DB, "table": "old_t", "privs": ["INSERT"], **who},
    )
    assert res["change"]["after"] == "INSERT"
    _run(api, cid, "mysql.access.revoke_database", {"database": MY_DB, "privs": ["SELECT"], **who})
    assert not _can_read(
        replace(mysql_env, database=MY_DB), MEMBER, PASSWORD, f"SELECT * FROM `{MY_DB}`.new_t"
    )
