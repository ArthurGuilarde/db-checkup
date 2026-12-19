"""Consulta do rastro de auditoria no PostgreSQL 17 e no MySQL 8."""

from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Any

import pytest

from dbcheckup.audit import rollout
from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from testenv.settings import SampleDatabase

TABLE = "trail_pedidos"


def _admin(db: SampleDatabase) -> Session:
    return open_session(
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


def _key(db: SampleDatabase) -> str:
    return f"{'public' if db.engine == 'postgresql' else db.database}.{TABLE}"


def _drop(session: Session, db: SampleDatabase) -> None:
    session.fetch_all(f"DROP TABLE IF EXISTS {_key(db)}")
    if db.engine == "postgresql":
        session.fetch_all(f"DROP SCHEMA IF EXISTS {rollout.AUDIT_SCHEMA} CASCADE")
    else:
        session.fetch_all(f"DROP DATABASE IF EXISTS {rollout.AUDIT_SCHEMA}")


@pytest.fixture
def audited(any_db: SampleDatabase) -> Iterator[str]:
    """Uma tabela com a trilha e os triggers da implantação e três mudanças feitas."""
    key = _key(any_db)
    session = _admin(any_db)
    try:
        _drop(session, any_db)
        session.fetch_all(f"CREATE TABLE {key} (id integer PRIMARY KEY, nome varchar(40))")
        if any_db.engine == "postgresql":
            statements = [
                *rollout.pg_trail_statements(),
                rollout.pg_function_statement(),
                *rollout.pg_trigger_statements(key),
            ]
        else:
            statements = [
                *rollout.mysql_trail_statements(),
                *rollout.mysql_trigger_statements(key, ["id", "nome"]),
            ]
        for sql in statements:
            session.fetch_all(sql)
        session.fetch_all(f"INSERT INTO {key} VALUES (1, 'a')")
        time.sleep(0.05)
        session.fetch_all(f"UPDATE {key} SET nome = 'b' WHERE id = 1")
        time.sleep(0.05)
        session.fetch_all(f"DELETE FROM {key} WHERE id = 1")
        yield key
    finally:
        _drop(session, any_db)
        session.close()


def _search(any_db: SampleDatabase, query: dict[str, Any]) -> dict[str, Any]:
    api = BridgeApi()
    form = {
        "name": f"Teste {time.time_ns()}",
        "engine": any_db.engine,
        "host": any_db.host,
        "port": any_db.port,
        "username": any_db.user,
        "database": any_db.database,
    }
    cid = int(
        api.call("connections.create", {"connection": form, "password": any_db.password})["result"][
            "id"
        ]
    )
    try:
        assert api.call("connections.open", {"id": cid})["ok"] is True
        res = api.call("audit.trail_search", {"id": cid, "query": query})
        assert res["ok"] is True, res
        return res["result"]  # type: ignore[no-any-return]
    finally:
        api.call("connections.close", {"id": cid})


def test_search_finds_who_did_what_with_before_and_after(
    any_db: SampleDatabase, audited: str
) -> None:
    """Busca por objeto e devolve o detalhe de cada mudança."""
    result = _search(any_db, {"object": TABLE, "source": "trail"})
    assert result["trail_exists"] is True
    events = result["events"]
    assert [e["action"] for e in events] == ["DELETE", "UPDATE", "INSERT"]
    update = events[1]
    assert update["before"] == {"id": 1, "nome": "a"}
    assert update["after"] == {"id": 1, "nome": "b"}
    assert update["changed"] == ["nome"]
    assert update["user"]
    assert update["object"].endswith(f".{TABLE}")
    assert update["at_local"].count(":") == 2
    assert len(update["at_local"].split(".")[1]) == 3


def test_search_filters_by_action_user_result_and_period(
    any_db: SampleDatabase, audited: str
) -> None:
    """Ação, usuário, resultado e período."""
    base = {"object": TABLE, "source": "trail"}
    deletes = _search(any_db, {**base, "action": "DELETE"})["events"]
    assert [e["action"] for e in deletes] == ["DELETE"]
    user = deletes[0]["user"]
    assert len(_search(any_db, {**base, "user": user[:3].upper()})["events"]) == 3
    assert _search(any_db, {**base, "user": "ninguem-assim"})["events"] == []
    assert _search(any_db, {**base, "result": "error"})["events"] == []
    assert len(_search(any_db, {**base, "result": "ok"})["events"]) == 3
    assert _search(any_db, {**base, "start": "2099-01-01T00:00:00.000"})["events"] == []
    first = _search(any_db, base)["events"][-1]
    start = first["at_local"].replace(" ", "T")
    assert len(_search(any_db, {**base, "start": start})["events"]) == 3
    assert _search(any_db, {**base, "end": start})["events"][0]["action"] == "INSERT"


def test_search_without_the_trail_table_says_so(any_db: SampleDatabase) -> None:
    session = _admin(any_db)
    try:
        _drop(session, any_db)
    finally:
        session.close()
    result = _search(any_db, {"source": "trail"})
    assert result["trail_exists"] is False
    assert result["events"] == []
