"""Remover usuário e ações em vários usuários em bancos reais, objetos `many_`."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, open_session
from testenv.settings import SampleDatabase

ANA, BIA, GROUP = "many_ana", "many_bia", "many_grupo"
PASSWORD = "manypass"
TABLE = "many_t"


def _exec(db: SampleDatabase, *statements: str) -> list[Any]:
    session = open_session(
        ConnectionParams(
            engine=db.engine,  # type: ignore[arg-type]
            host=db.host,
            port=db.port,
            username=db.user,
            password=db.password,
            database=db.database,
            read_only=False,
        )
    )
    try:
        rows: list[Any] = []
        for sql in statements:
            rows = session.fetch_all(sql)
        return rows
    finally:
        session.close()


def _clean(db: SampleDatabase) -> None:
    if db.engine == "mysql":
        _exec(
            db,
            f"DROP VIEW IF EXISTS {TABLE}_v",
            f"DROP USER IF EXISTS {ANA}@'%', {BIA}@'%'",
            f"DROP ROLE IF EXISTS {GROUP}",
        )
    else:
        _exec(
            db,
            f"DROP TABLE IF EXISTS {TABLE}",
            *(f"DROP ROLE IF EXISTS {r}" for r in (ANA, BIA, GROUP)),
        )


@pytest.fixture(params=["postgresql", "mysql"])
def env(request: pytest.FixtureRequest) -> Iterator[SampleDatabase]:
    engine = "pg_db" if request.param == "postgresql" else "mysql_db"
    db: SampleDatabase = request.getfixturevalue(engine)
    _clean(db)
    create = (
        "CREATE USER {}@'%' IDENTIFIED BY '{}'"
        if db.engine == "mysql"
        else "CREATE ROLE {} LOGIN PASSWORD '{}'"
    )
    _exec(db, *(create.format(u, PASSWORD) for u in (ANA, BIA)), f"CREATE ROLE {GROUP}")
    yield db
    _clean(db)


def _connection(api: BridgeApi, db: SampleDatabase) -> int:
    form = {
        "name": "varios",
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


def _call(api: BridgeApi, cid: int, db: SampleDatabase, action: str, **params: Any) -> Any:
    return api.call(
        "interventions.run",
        {
            "id": cid,
            "intervention": f"{db.engine}.access.user.{action}",
            "params": params,
            "confirmed": True,
        },
    )


def _users(api: BridgeApi, cid: int) -> dict[str, Any]:
    return {u["name"]: u for u in api.call("access.roles", {"id": cid})["result"]["users"]}


def _pairs(db: SampleDatabase, *names: str) -> list[list[str]]:
    return [[n, "%" if db.engine == "mysql" else ""] for n in names]


def test_batch_group_disable_enable_and_drop(env: SampleDatabase) -> None:
    """a mesma ação em duas contas; um erro não para o resto."""
    api = BridgeApi()
    cid = _connection(api, env)
    both = _pairs(env, ANA, BIA)
    add = "add_to_group_default_many" if env.engine == "mysql" else "add_to_group_many"
    done = _call(api, cid, env, add, accounts=both, group=GROUP)
    assert done["ok"] is True, done
    assert all(GROUP in _users(api, cid)[u]["groups"] for u in (ANA, BIA))
    assert _call(api, cid, env, "disable_many", accounts=both)["ok"] is True
    assert all(_users(api, cid)[u]["inactive"] for u in (ANA, BIA))
    assert _call(api, cid, env, "enable_many", accounts=both)["ok"] is True
    assert not any(_users(api, cid)[u]["inactive"] for u in (ANA, BIA))
    # a conta que não existe falha no 1º comando, o 2º dela não roda e a outra segue
    mixed = _pairs(env, "many_nao_existe", ANA)
    steps = _call(api, cid, env, "disable_many", accounts=mixed)["result"]["steps"]
    assert [bool(s.get("error")) for s in steps] == [True] + [False] * (len(steps) - 1)
    assert len(steps) == (2 if env.engine == "mysql" else 3)
    done = _call(api, cid, env, "drop", accounts=both)["result"]
    assert [s.get("error") for s in done["steps"]] == [None, None]
    assert not {ANA, BIA} & set(_users(api, cid))


def test_own_account_is_never_removed(env: SampleDatabase) -> None:
    """a lista marca a própria conta e nem a prévia nem a execução a removem."""
    api = BridgeApi()
    cid = _connection(api, env)
    own = [u for u in _users(api, cid).values() if u["own"]]
    assert [u["name"] for u in own] == [env.user]
    accounts = [*_pairs(env, ANA), [own[0]["name"], own[0]["host"]]]
    for action in ("drop", "disable_many"):
        refused = _call(api, cid, env, action, accounts=accounts)
        assert refused["error"]["code"] == "own_account"
        preview = api.call(
            "interventions.preview",
            {
                "id": cid,
                "intervention": f"{env.engine}.access.user.{action}",
                "params": {"accounts": accounts},
            },
        )
        assert preview["error"]["code"] == "own_account"
    # nada rodou, nem na conta que podia ser removida
    assert ANA in _users(api, cid)
    assert not _users(api, cid)[ANA]["inactive"]


def test_preview_tells_what_depends_on_the_account(env: SampleDatabase) -> None:
    """DEFINER no MySQL; objetos e permissões no PostgreSQL, que recusa a remoção."""
    api = BridgeApi()
    cid = _connection(api, env)
    if env.engine == "mysql":
        _exec(env, f"CREATE DEFINER={ANA}@'%' VIEW {TABLE}_v AS SELECT 1 AS um")
    else:
        _exec(env, f"CREATE TABLE {TABLE} (id int)", f"GRANT SELECT ON {TABLE} TO {ANA}")
    params = {"accounts": _pairs(env, ANA, BIA)}
    name = f"{env.engine}.access.user.drop"
    preview = api.call("interventions.preview", {"id": cid, "intervention": name, "params": params})
    ana, bia = preview["result"]["account_impact"]
    if env.engine == "mysql":
        assert (ana["definers"], bia["definers"]) == (1, 0)
        return
    assert (ana["owned_objects"], ana["privileges"], bia["privileges"]) == (0, 1, 0)
    steps = _call(api, cid, env, "drop", **params)["result"]["steps"]
    assert [bool(s.get("error")) for s in steps] == [True, False]
    assert set(_users(api, cid)) & {ANA, BIA} == {ANA}
