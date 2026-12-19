"""Intervenções de grupo contra o ambiente de teste, com objetos de prefixo grp_."""

from __future__ import annotations

from collections.abc import Iterator, Mapping

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from testenv.settings import SampleDatabase

GROUP = "grp_grupo"
OWNER_GROUP = "grp_dono"
USER = "grp_usuario"
TABLE = "grp_tabela"
MYSQL_ROOT = "root"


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
            inherit_timeouts=True,
        )
    )


def _connection(api: BridgeApi, db: SampleDatabase, user: str | None = None) -> int:
    form = {
        "name": f"Grupos {user or db.user}",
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


def _run(api: BridgeApi, cid: int, intervention: str, params: Mapping[str, object]) -> dict:  # type: ignore[type-arg]
    return api.call(
        "interventions.run",
        {"id": cid, "intervention": intervention, "params": params, "confirmed": True},
    )


def _preview(api: BridgeApi, cid: int, intervention: str, params: Mapping[str, object]) -> dict:  # type: ignore[type-arg]
    return api.call(
        "interventions.preview", {"id": cid, "intervention": intervention, "params": params}
    )


def _cleanup_pg(db: SampleDatabase) -> None:
    admin = _session(db)
    try:
        admin.fetch_all(f'DROP TABLE IF EXISTS public."{TABLE}"')
        for role in (GROUP, OWNER_GROUP, USER):
            admin.fetch_all(f'DROP ROLE IF EXISTS "{role}"')
    finally:
        admin.close()


@pytest.fixture
def pg_clean(pg_db: SampleDatabase) -> Iterator[SampleDatabase]:
    _cleanup_pg(pg_db)
    admin = _session(pg_db)
    try:
        admin.fetch_all(f'CREATE ROLE "{USER}" NOLOGIN')
    finally:
        admin.close()
    yield pg_db
    _cleanup_pg(pg_db)


@pytest.fixture
def mysql_clean(mysql_db: SampleDatabase) -> Iterator[SampleDatabase]:
    def clean() -> None:
        admin = _session(mysql_db, MYSQL_ROOT)
        try:
            admin.fetch_all(f"DROP ROLE IF EXISTS '{GROUP}'")
            admin.fetch_all(f"DROP USER IF EXISTS '{USER}'@'%'")
        finally:
            admin.close()

    clean()
    admin = _session(mysql_db, MYSQL_ROOT)
    try:
        admin.fetch_all(f"CREATE USER '{USER}'@'%' IDENTIFIED BY 'x'")
    finally:
        admin.close()
    yield mysql_db
    clean()


def _pg_members(db: SampleDatabase) -> list[str]:
    admin = _session(db)
    try:
        rows = admin.fetch_all(
            "SELECT m.rolname FROM pg_auth_members a JOIN pg_roles g ON g.oid = a.roleid "
            "JOIN pg_roles m ON m.oid = a.member WHERE g.rolname = %s",
            (GROUP,),
        )
    finally:
        admin.close()
    return [str(r[0]) for r in rows]


def test_postgres_group_lifecycle(pg_clean: SampleDatabase) -> None:
    """No PostgreSQL."""
    api = BridgeApi()
    cid = _connection(api, pg_clean)
    created = _run(api, cid, "postgresql.access.group.create", {"group": GROUP})
    assert created["ok"] is True, created
    assert created["result"]["steps"][0]["sql"] == f'CREATE ROLE "{GROUP}" NOLOGIN'
    member = {"group": GROUP, "user": USER}
    assert _run(api, cid, "postgresql.access.group.add_member", member)["ok"] is True
    assert _pg_members(pg_clean) == [USER]
    preview = _preview(api, cid, "postgresql.access.group.drop", {"group": GROUP})
    check = preview["result"]["group_check"]
    assert (check["members"], check["owned_objects"], check["blocked"]) == (1, 0, False)
    assert _run(api, cid, "postgresql.access.group.remove_member", member)["ok"] is True
    assert _pg_members(pg_clean) == []
    assert _run(api, cid, "postgresql.access.group.drop", {"group": GROUP})["ok"] is True
    log = api.call("interventions.log", {"id": cid})["result"]
    assert {e["intervention_id"] for e in log} >= {
        "postgresql.access.group.create",
        "postgresql.access.group.drop",
    }


def test_postgres_drop_is_refused_when_the_role_owns_objects(pg_clean: SampleDatabase) -> None:
    """A prévia explica e a intervenção não roda."""
    admin = _session(pg_clean)
    try:
        admin.fetch_all(f'CREATE ROLE "{OWNER_GROUP}" NOLOGIN')
        admin.fetch_all(f'CREATE TABLE public."{TABLE}" (id int)')
        admin.fetch_all(f'ALTER TABLE public."{TABLE}" OWNER TO "{OWNER_GROUP}"')
    finally:
        admin.close()
    api = BridgeApi()
    cid = _connection(api, pg_clean)
    params = {"group": OWNER_GROUP}
    preview = _preview(api, cid, "postgresql.access.group.drop", params)
    check = preview["result"]["group_check"]
    assert check["owned_objects"] >= 1
    assert check["blocked"] is True
    assert preview["result"]["blocked"] is True
    res = _run(api, cid, "postgresql.access.group.drop", params)
    assert res["ok"] is False
    assert res["error"]["code"] == "group_in_use"
    admin = _session(pg_clean)
    try:
        rows = admin.fetch_all("SELECT 1 FROM pg_roles WHERE rolname = %s", (OWNER_GROUP,))
    finally:
        admin.close()
    assert rows, "o papel não pode ter sido excluído"


def test_postgres_safe_mode_blocks_group_changes(pg_clean: SampleDatabase) -> None:
    """Modo seguro e confirmação."""
    api = BridgeApi()
    cid = _connection(api, pg_clean)
    api.call("connections.set_safe_mode", {"id": cid, "enabled": True})
    res = _run(api, cid, "postgresql.access.group.create", {"group": GROUP})
    assert res["ok"] is False
    assert res["error"]["code"] == "safe_mode_on"
    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    res = api.call(
        "interventions.run",
        {
            "id": cid,
            "intervention": "postgresql.access.group.create",
            "params": {"group": GROUP},
        },
    )
    assert res["error"]["code"] == "confirmation_required"


def _mysql_edges(db: SampleDatabase) -> list[tuple[str, str]]:
    admin = _session(db, MYSQL_ROOT)
    try:
        rows = admin.fetch_all(
            "SELECT TO_USER, TO_HOST FROM mysql.role_edges WHERE FROM_USER = %s", (GROUP,)
        )
        return [(str(r[0]), str(r[1])) for r in rows]
    finally:
        admin.close()


def test_mysql_group_lifecycle_with_default_role(mysql_clean: SampleDatabase) -> None:
    """No MySQL 8.0+."""
    api = BridgeApi()
    cid = _connection(api, mysql_clean, MYSQL_ROOT)
    assert _run(api, cid, "mysql.access.group.create", {"group": GROUP})["ok"] is True
    member = {"group": GROUP, "user": USER, "host": "%"}
    assert _run(api, cid, "mysql.access.group.add_member", member)["ok"] is True
    assert _mysql_edges(mysql_clean) == [(USER, "%")]
    admin = _session(mysql_clean, MYSQL_ROOT)
    try:
        before = admin.fetch_all(
            "SELECT count(*) FROM mysql.default_roles WHERE USER = %s", (USER,)
        )
        assert int(before[0][0]) == 0
    finally:
        admin.close()
    res = _run(api, cid, "mysql.access.group.add_member_default", member)
    assert res["ok"] is True, res
    assert [s["sql"] for s in res["result"]["steps"]] == [
        f"GRANT '{GROUP}' TO '{USER}'@'%'",
        f"SET DEFAULT ROLE ALL TO '{USER}'@'%'",
    ]
    admin = _session(mysql_clean, MYSQL_ROOT)
    try:
        defaults = admin.fetch_all(
            "SELECT DEFAULT_ROLE_USER FROM mysql.default_roles WHERE USER = %s", (USER,)
        )
    finally:
        admin.close()
    assert [str(r[0]) for r in defaults] == [GROUP]
    preview = _preview(api, cid, "mysql.access.group.drop", {"group": GROUP})
    check = preview["result"]["group_check"]
    assert (check["supported"], check["members"], check["blocked"]) == (True, 1, False)
    assert _run(api, cid, "mysql.access.group.remove_member", member)["ok"] is True
    assert _mysql_edges(mysql_clean) == []
    assert _run(api, cid, "mysql.access.group.drop", {"group": GROUP})["ok"] is True
