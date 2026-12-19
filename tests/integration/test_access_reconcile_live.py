"""Reconciliar permissões contra o ambiente de teste, com objetos `recon_`."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from dbcheckup.access.reconcile import read_reconcile_plan
from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, DbAccessError, Session, open_session
from testenv.settings import SampleDatabase

GROUP = "recon_group"
MEMBER = "recon_member"
OWNER = "recon_owner"
SCHEMA = "recon_s"
PASSWORD = "reconpass"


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


def _can_read(db: SampleDatabase, sql: str) -> bool:
    try:
        session = _session(db, MEMBER, PASSWORD)
    except DbAccessError:
        return False
    try:
        session.fetch_all(sql)
        return True
    except DbAccessError:
        return False
    finally:
        session.close()


def _drop(db: SampleDatabase) -> None:
    admin = _session(db)
    try:
        admin.fetch_all(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        for role in (MEMBER, OWNER, GROUP):
            if admin.fetch_all("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)):
                admin.fetch_all(f'DROP OWNED BY "{role}"')
            admin.fetch_all(f'DROP ROLE IF EXISTS "{role}"')
    finally:
        admin.close()


@pytest.fixture
def pg_env(pg_db: SampleDatabase) -> Iterator[SampleDatabase]:
    _drop(pg_db)
    admin = _session(pg_db)
    try:
        admin.fetch_all(f'CREATE ROLE "{GROUP}" NOLOGIN')
        admin.fetch_all(f'CREATE ROLE "{MEMBER}" LOGIN PASSWORD \'{PASSWORD}\' IN ROLE "{GROUP}"')
        admin.fetch_all(f"CREATE ROLE \"{OWNER}\" LOGIN PASSWORD '{PASSWORD}'")
        admin.fetch_all(f'CREATE SCHEMA "{SCHEMA}"')
        admin.fetch_all(f'GRANT CREATE, USAGE ON SCHEMA "{SCHEMA}" TO "{OWNER}"')
        admin.fetch_all(f'GRANT CONNECT ON DATABASE "{pg_db.database}" TO "{GROUP}"')
        admin.fetch_all(f'CREATE TABLE "{SCHEMA}".mine (id serial PRIMARY KEY, v text)')
    finally:
        admin.close()
    # tabela criada por OUTRO dono
    other = _session(pg_db, OWNER, PASSWORD)
    try:
        other.fetch_all(f'CREATE TABLE "{SCHEMA}".theirs (id serial PRIMARY KEY, v text)')
    finally:
        other.close()
    yield pg_db
    _drop(pg_db)


def _connection(api: BridgeApi, db: SampleDatabase) -> int:
    form = {
        "name": "reconcile",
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


def _plan(api: BridgeApi, cid: int, model: str = "read") -> dict[str, Any]:
    res = api.call(
        "access.reconcile_plan",
        {"id": cid, "group": GROUP, "schema": SCHEMA, "model": model},
    )
    assert res["ok"] is True, res
    return res["result"]  # type: ignore[no-any-return]


def test_other_owner_table_is_found_and_fixed_by_the_actions(pg_env: SampleDatabase) -> None:
    """Acha, corrige e o grupo passa a ler."""
    db = pg_env
    api = BridgeApi()
    cid = _connection(api, db)
    assert not _can_read(db, f'SELECT * FROM "{SCHEMA}".theirs')

    plan = _plan(api, cid)
    assert plan["applicable"] is True
    objects = {i["object"]: i for i in plan["items"] if i["kind"] == "missing_grant"}
    assert objects[f"{SCHEMA}.theirs"]["owner"] == OWNER
    assert objects[f"{SCHEMA}.mine"]["owner"] == db.user
    assert SCHEMA in objects  # falta USAGE no schema
    assert objects[f"{SCHEMA}.mine_id_seq"]["type"] == "sequence"
    owners = {i["owner"] for i in plan["items"] if i["kind"] == "missing_default"}
    assert {OWNER, db.user} <= owners
    interventions = [a["intervention"] for a in plan["actions"]]
    assert interventions[0] == "postgresql.access.grant_schema"
    assert interventions[-1] == "postgresql.access.grant_default"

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

    assert _can_read(db, f'SELECT * FROM "{SCHEMA}".theirs')
    assert _can_read(db, f'SELECT * FROM "{SCHEMA}".mine')
    # objetos novos de cada dono já nascem com o acesso
    for user, password in ((OWNER, PASSWORD), (db.user, db.password)):
        creator = _session(db, user, password)
        try:
            creator.fetch_all(f'CREATE TABLE "{SCHEMA}".new_{user[-5:]} (id int)')
        finally:
            creator.close()
        assert _can_read(db, f'SELECT * FROM "{SCHEMA}".new_{user[-5:]}')

    again = _plan(api, cid)
    assert [i for i in again["items"] if i["kind"] == "missing_grant"] == []
    assert again["actions"] == []


def test_write_model_asks_for_write_permissions(pg_env: SampleDatabase) -> None:
    """O modelo escolhido muda o que é esperado."""
    session = _session(pg_env, read_only=True)
    try:
        plan = read_reconcile_plan(session, GROUP, SCHEMA, "read_write")
    finally:
        session.close()
    theirs = next(i for i in plan["items"] if i["object"] == f"{SCHEMA}.theirs")
    assert theirs["missing"] == ["SELECT", "INSERT", "UPDATE", "DELETE"]


def test_unknown_group_is_refused(pg_env: SampleDatabase) -> None:
    session = _session(pg_env, read_only=True)
    try:
        with pytest.raises(Exception, match="não existe"):
            read_reconcile_plan(session, "recon_nao_existe", SCHEMA, "read")
    finally:
        session.close()


def test_mysql_is_not_applicable(mysql_db: SampleDatabase) -> None:
    """No MySQL não há o que reconciliar."""
    session = _session(mysql_db, read_only=True)
    try:
        plan = read_reconcile_plan(session, "qualquer", None, "read")
    finally:
        session.close()
    assert plan["applicable"] is False
    assert plan["items"] == []
    assert plan["actions"] == []
    assert plan["explanation"]["pt"]
    assert plan["explanation"]["en"]
