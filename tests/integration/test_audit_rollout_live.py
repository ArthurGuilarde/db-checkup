"""Implantação guiada da auditoria no PostgreSQL 17 e no MySQL 8."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from dbcheckup.audit import rollout
from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from testenv.settings import SampleDatabase

TABLE = "rollout_pedidos"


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


def _trail(db: SampleDatabase) -> str:
    return f"{rollout.AUDIT_SCHEMA}.{rollout.AUDIT_TABLE}"


def _cleanup(db: SampleDatabase) -> None:
    session = _admin(db)
    try:
        session.fetch_all(f"DROP TABLE IF EXISTS {_key(db)}")
        if db.engine == "postgresql":
            session.fetch_all(f"DROP SCHEMA IF EXISTS {rollout.AUDIT_SCHEMA} CASCADE")
        else:
            session.fetch_all(f"DROP DATABASE IF EXISTS {rollout.AUDIT_SCHEMA}")
    finally:
        session.close()


@pytest.fixture
def critical_table(any_db: SampleDatabase) -> Iterator[str]:
    _cleanup(any_db)
    session = _admin(any_db)
    try:
        session.fetch_all(f"CREATE TABLE {_key(any_db)} (id integer PRIMARY KEY, nome varchar(40))")
    finally:
        session.close()
    yield _key(any_db)
    _cleanup(any_db)


def _connection(api: BridgeApi, db: SampleDatabase, safe_mode: bool) -> int:
    form = {
        "name": "Teste",
        "engine": db.engine,
        "host": db.host,
        "port": db.port,
        "username": db.user,
        "database": db.database,
    }
    res = api.call("connections.create", {"connection": form, "password": db.password})
    cid = int(res["result"]["id"])
    if not safe_mode:
        api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    assert api.call("connections.open", {"id": cid})["ok"] is True
    return cid


def _plan(api: BridgeApi, cid: int, key: str) -> tuple[dict[str, Any], dict[str, Any]]:
    assert api.call("audit.set_critical", {"id": cid, "tables": [key]})["ok"] is True
    ready = api.call("audit.readiness", {"id": cid})
    assert ready["ok"] is True, ready
    plan = api.call("audit.rollout_plan", {"id": cid, "result": ready["result"]})
    assert plan["ok"] is True, plan
    return ready["result"], plan["result"]


def _missing_objects(result: dict[str, Any]) -> list[str]:
    return [m["object"] for q in result["questions"] for m in q["missing"]]


def test_safe_mode_blocks_the_rollout(any_db: SampleDatabase, critical_table: str) -> None:
    """(ADR-008): com o modo seguro ligado nada é aplicado."""
    api = BridgeApi()
    cid = _connection(api, any_db, safe_mode=True)
    try:
        _, plan = _plan(api, cid, critical_table)
        assert plan["safe_mode"] is True
        first = plan["items"][0]
        res = api.call(
            "findings.run", {"id": cid, "statements": first["statements"], "confirmed": True}
        )
        assert res["ok"] is False
        assert res["error"]["code"] == "safe_mode_on"
    finally:
        api.call("connections.close", {"id": cid})


def test_rollout_creates_the_trail_and_records_changes(
    any_db: SampleDatabase, critical_table: str
) -> None:
    """Aplica o plano como intervenção confirmada e o trigger grava a trilha."""
    api = BridgeApi()
    cid = _connection(api, any_db, safe_mode=False)
    try:
        before, plan = _plan(api, cid, critical_table)
        assert critical_table in _missing_objects(before)
        applied = [i for i in plan["items"] if i["kind"] == "apply"]
        assert f"trigger:{critical_table}" in [i["id"] for i in applied]
        for item in applied:
            res = api.call(
                "findings.run",
                {
                    "id": cid,
                    "statements": item["statements"],
                    "rule_id": f"audit.rollout:{item['id']}",
                },
            )
            assert res["error"]["code"] == "confirmation_required"
            res = api.call(
                "findings.run",
                {
                    "id": cid,
                    "statements": item["statements"],
                    "rule_id": f"audit.rollout:{item['id']}",
                    "confirmed": True,
                },
            )
            assert res["ok"] is True, (item["id"], res)
            assert res["result"]["entry"]["status"] == "ok"
        session = _admin(any_db)
        try:
            session.fetch_all(f"INSERT INTO {critical_table} VALUES (1, 'a')")
            session.fetch_all(f"UPDATE {critical_table} SET nome = 'b' WHERE id = 1")
            session.fetch_all(f"DELETE FROM {critical_table} WHERE id = 1")
            rows = session.fetch_all(
                f"SELECT tp_acao, nm_usuario, nm_esquema, nm_tabela, st_resultado, qt_linhas, "
                f"vl_antes, vl_depois, dh_evento FROM {_trail(any_db)} ORDER BY id"
            )
        finally:
            session.close()
        assert [r[0] for r in rows] == ["INSERT", "UPDATE", "DELETE"]
        assert all(r[3] == TABLE and r[4] == "ok" and r[5] == 1 and r[1] for r in rows)
        assert rows[0][6] is None
        assert rows[2][7] is None
        assert rows[1][6] is not None
        assert rows[1][7] is not None
        after = api.call("audit.readiness", {"id": cid})["result"]
        assert critical_table not in _missing_objects(after)
    finally:
        api.call("connections.close", {"id": cid})
