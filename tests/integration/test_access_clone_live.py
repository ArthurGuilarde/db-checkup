"""Clonar permissões contra o ambiente de teste, com objetos `clone_`."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from dbcheckup.access.clone import read_clone_plan
from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from testenv.settings import SampleDatabase

SRC = "clone_origem"
DST = "clone_destino"
GROUPS = ("clone_g1", "clone_g2", "clone_dono")
SCHEMA = "clone_s"
SCHEMA2 = "clone_s2"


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


def _exec(session: Session, *statements: str) -> None:
    for sql in statements:
        session.fetch_all(sql)


def _drop_pg(db: SampleDatabase) -> None:
    admin = _session(db)
    try:
        _exec(
            admin,
            f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE',
            f'DROP SCHEMA IF EXISTS "{SCHEMA2}" CASCADE',
        )
        for role in (SRC, DST, *GROUPS):
            if admin.fetch_all("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)):
                _exec(admin, f'DROP OWNED BY "{role}"')
            _exec(admin, f'DROP ROLE IF EXISTS "{role}"')
    finally:
        admin.close()


@pytest.fixture
def pg_env(pg_db: SampleDatabase) -> Iterator[SampleDatabase]:
    _drop_pg(pg_db)
    admin = _session(pg_db)
    try:
        _exec(
            admin,
            *(f'CREATE ROLE "{g}" NOLOGIN' for g in GROUPS),
            f'CREATE ROLE "{SRC}" LOGIN IN ROLE "clone_g1"',
            f'CREATE ROLE "{DST}" LOGIN IN ROLE "clone_g2"',
            f'CREATE SCHEMA "{SCHEMA}"',
            f'CREATE SCHEMA "{SCHEMA2}"',
            f'CREATE TABLE "{SCHEMA}".t1 (id serial PRIMARY KEY)',
            f'CREATE TABLE "{SCHEMA}".t2 (id int, v int)',
            f'CREATE TABLE "{SCHEMA2}".t3 (id int)',
            f'ALTER TABLE "{SCHEMA2}".t3 OWNER TO "clone_dono"',
            f'GRANT USAGE ON SCHEMA "{SCHEMA}" TO "{SRC}"',
            f'GRANT USAGE, CREATE ON SCHEMA "{SCHEMA2}" TO "{DST}"',
            f'GRANT SELECT, INSERT ON "{SCHEMA}".t1 TO "{SRC}"',
            f'GRANT SELECT, DELETE ON "{SCHEMA}".t1 TO "{DST}"',
            f'GRANT SELECT ON "{SCHEMA}".t2 TO "{SRC}" WITH GRANT OPTION',
            f'GRANT UPDATE ON "{SCHEMA}".t2 TO "{DST}"',
            f'GRANT USAGE, UPDATE ON SEQUENCE "{SCHEMA}".t1_id_seq TO "{SRC}"',
            f'GRANT SELECT ON SEQUENCE "{SCHEMA}".t1_id_seq TO "{DST}"',
            f'GRANT SELECT ON "{SCHEMA2}".t3 TO "{SRC}"',
            f'GRANT CONNECT ON DATABASE "{pg_db.database}" TO "{SRC}"',
            f'GRANT CONNECT, TEMPORARY ON DATABASE "{pg_db.database}" TO "{DST}"',
            f'GRANT SELECT (v) ON "{SCHEMA}".t2 TO "{DST}"',
            f'ALTER DEFAULT PRIVILEGES FOR ROLE "clone_dono" IN SCHEMA "{SCHEMA}" '
            f'GRANT SELECT ON TABLES TO "{SRC}"',
            f'ALTER DEFAULT PRIVILEGES FOR ROLE "clone_dono" IN SCHEMA "{SCHEMA}" '
            f'GRANT USAGE ON SEQUENCES TO "{DST}"',
        )
    finally:
        admin.close()
    yield pg_db
    _drop_pg(pg_db)


def _drop_mysql(db: SampleDatabase) -> None:
    admin = _session(db)
    try:
        _exec(
            admin,
            f"DROP USER IF EXISTS '{SRC}'@'%', '{DST}'@'%', 'clone_g1'@'%', 'clone_g2'@'%'",
            "DROP DATABASE IF EXISTS clone_db1",
            "DROP DATABASE IF EXISTS clone_db2",
        )
    finally:
        admin.close()


@pytest.fixture
def mysql_env(mysql_db: SampleDatabase) -> Iterator[SampleDatabase]:
    _drop_mysql(mysql_db)
    admin = _session(mysql_db)
    try:
        _exec(
            admin,
            "CREATE DATABASE clone_db1",
            "CREATE DATABASE clone_db2",
            "CREATE TABLE clone_db1.t1 (id int)",
            "CREATE TABLE clone_db1.t2 (id int, v int)",
            "CREATE ROLE 'clone_g1', 'clone_g2'",
            f"CREATE USER '{SRC}'@'%' IDENTIFIED BY 'x'",
            f"CREATE USER '{DST}'@'%' IDENTIFIED BY 'x'",
            f"GRANT 'clone_g1' TO '{SRC}'@'%'",
            f"GRANT 'clone_g2' TO '{DST}'@'%'",
            f"SET DEFAULT ROLE 'clone_g1' TO '{SRC}'@'%'",
            f"GRANT SELECT, PROCESS, SHOW DATABASES, BACKUP_ADMIN ON *.* TO '{SRC}'@'%'",
            f"GRANT SELECT, RELOAD, FLUSH_TABLES ON *.* TO '{DST}'@'%'",
            f"GRANT SELECT, EXECUTE, LOCK TABLES ON clone_db1.* TO '{SRC}'@'%'",
            f"GRANT SELECT, EVENT ON clone_db1.* TO '{DST}'@'%'",
            f"GRANT ALL ON clone_db2.* TO '{DST}'@'%'",
            f"GRANT SELECT, INSERT ON clone_db1.t1 TO '{SRC}'@'%' WITH GRANT OPTION",
            f"GRANT DELETE ON clone_db1.t1 TO '{DST}'@'%'",
            f"GRANT UPDATE ON clone_db1.t2 TO '{DST}'@'%'",
            f"GRANT SELECT (v) ON clone_db1.t2 TO '{DST}'@'%'",
        )
    finally:
        admin.close()
    yield mysql_db
    _drop_mysql(mysql_db)


def _connection(api: BridgeApi, db: SampleDatabase) -> int:
    form = {
        "name": "clone",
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


def _plan(api: BridgeApi, cid: int, host: str) -> dict[str, Any]:
    res = api.call(
        "access.clone_plan",
        {"id": cid, "source": SRC, "target": DST, "source_host": host, "target_host": host},
    )
    assert res["ok"] is True, res
    return res["result"]  # type: ignore[no-any-return]


def _run_all(api: BridgeApi, cid: int, plan: dict[str, Any]) -> None:
    for action in plan["actions"]:
        res = api.call(
            "interventions.run",
            {
                "id": cid,
                "intervention": action["intervention"],
                "params": action["params"],
                "confirmed": True,
            },
        )
        assert res["ok"] is True, (action, res)


def test_postgres_clone_makes_the_target_equal_to_the_source(pg_env: SampleDatabase) -> None:
    """Lê, roda pelo `interventions.run` e fica igual."""
    api = BridgeApi()
    cid = _connection(api, pg_env)
    plan = _plan(api, cid, "")
    assert plan["counts"]["join"] == 1
    assert plan["counts"]["leave"] == 1
    kinds = [i["kind"] for i in plan["items"]]
    assert kinds == sorted(kinds, key=["join", "grant", "revoke", "leave"].index)
    interventions = {a["intervention"] for a in plan["actions"]}
    assert "postgresql.access.grant_sequence" in interventions
    assert "postgresql.access.revoke_sequence" in interventions
    assert "postgresql.access.grant_default_tables" in interventions
    codes = {w["code"] for w in plan["warnings"]}
    assert {"attributes_not_cloned", "column_privileges", "other_database"} <= codes
    # o GRANT OPTION da origem em t2 vai junto, e o clone converge (2º plano vazio)
    assert any(i["option"] and i["object"] == f"{SCHEMA}.t2" for i in plan["items"])
    # o objeto do outro dono entra pelo ACL (não é de nenhum dos dois)
    assert any(i["object"] == f"{SCHEMA2}.t3" for i in plan["items"])

    _run_all(api, cid, plan)

    again = _plan(api, cid, "")
    assert again["actions"] == []
    assert again["counts"] == {"grant": 0, "revoke": 0, "join": 0, "leave": 0}


def test_postgres_unknown_role_and_same_role_are_refused(pg_env: SampleDatabase) -> None:
    session = _session(pg_env, read_only=True)
    try:
        with pytest.raises(Exception, match="não existe"):
            read_clone_plan(session, SRC, "", "clone_nao_existe", "")
        with pytest.raises(Exception, match="mesmo"):
            read_clone_plan(session, SRC, "", SRC, "")
        # o usuário da conexão (superusuário aqui) nunca é destino
        with pytest.raises(Exception, match="usuário que o app usa"):
            read_clone_plan(session, SRC, "", pg_env.user, "")
    finally:
        session.close()


def test_mysql_root_and_connection_user_are_protected(mysql_env: SampleDatabase) -> None:
    """Root e a conta da conexão não podem ser destino."""
    session = _session(mysql_env, read_only=True)
    try:
        hosts = session.fetch_all("SELECT host FROM mysql.user WHERE user = 'root' LIMIT 1")
        if hosts:
            with pytest.raises(Exception, match="administrador") as root:
                read_clone_plan(session, SRC, "%", "root", str(hosts[0][0]))
            assert getattr(root.value, "code", "") == "protected_target"
        me = str(session.fetch_all("SELECT CURRENT_USER()")[0][0])
        user, host = me.rsplit("@", 1)
        with pytest.raises(Exception, match="usuário que o app usa") as own:
            read_clone_plan(session, SRC, "%", user, host)
        assert getattr(own.value, "code", "") == "protected_target"
    finally:
        session.close()


def test_mysql_clone_makes_the_target_equal_to_the_source(mysql_env: SampleDatabase) -> None:
    """Global, banco, tabela e roles, e fica igual."""
    api = BridgeApi()
    cid = _connection(api, mysql_env)
    plan = _plan(api, cid, "%")
    interventions = [a["intervention"] for a in plan["actions"]]
    assert "mysql.access.grant_global" in interventions
    assert "mysql.access.revoke_global" in interventions
    assert interventions[0] == "mysql.access.group.add_member_default"
    assert interventions[-1] == "mysql.access.group.remove_member"
    codes = {w["code"] for w in plan["warnings"]}
    assert "column_privileges" in codes
    # o GRANT OPTION de clone_db1.t1 na origem vai junto
    assert any(i["option"] and i["object"] == "clone_db1.t1" for i in plan["items"])

    _run_all(api, cid, plan)

    again = _plan(api, cid, "%")
    assert again["actions"] == []
