"""Base das intervenções contra o ambiente de teste.

Uma intervenção de teste grava uma linha em `audit_log`: com o modo seguro ligado ela é bloqueada
e nada muda no banco; desligado e confirmado, ela roda, a linha aparece e o registro local guarda o
comando exato.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, open_session
from dbcheckup.interventions import Intervention, Param, register, unregister
from testenv.settings import SampleDatabase

TEXTS = {"pt": "Grava no audit_log", "en": "Writes to audit_log"}
ACTOR = "dbcheckup-intervention"


@pytest.fixture
def audit(any_db: SampleDatabase) -> Iterator[Intervention]:
    item = register(
        Intervention(
            id=f"test.{any_db.engine}.audit",
            engine="postgresql" if any_db.engine == "postgresql" else "mysql",
            title=TEXTS,
            description=TEXTS,
            effect=TEXTS,
            sql=f"INSERT INTO audit_log (actor, action) VALUES ('{ACTOR}', {{action:text}})",
            params=(Param("action", "text"),),
        )
    )
    yield item
    unregister(item.id)


def _count(db: SampleDatabase, action: str) -> int:
    session = open_session(
        ConnectionParams(
            engine=db.engine,  # type: ignore[arg-type]
            host=db.host,
            port=db.port,
            username=db.user,
            password=db.password,
            database=db.database,
        )
    )
    try:
        rows = session.fetch_all(
            "SELECT COUNT(*) FROM audit_log WHERE actor = %s AND action = %s", (ACTOR, action)
        )
        return int(rows[0][0])
    finally:
        session.close()


def test_intervention_runs_only_with_safe_mode_off(
    any_db: SampleDatabase, audit: Intervention
) -> None:
    api = BridgeApi()
    form = {
        "name": "Teste",
        "engine": audit.engine,
        "host": any_db.host,
        "port": any_db.port,
        "username": any_db.user,
        "database": any_db.database,
    }
    cid = api.call("connections.create", {"connection": form, "password": any_db.password})[
        "result"
    ]["id"]
    action = "it's a test"
    args = {"id": cid, "intervention": audit.id, "params": {"action": action}, "confirmed": True}

    before = _count(any_db, action)
    assert api.call("interventions.run", args)["error"]["code"] == "safe_mode_on"
    assert _count(any_db, action) == before

    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    res = api.call("interventions.run", args)
    assert res["ok"] is True, res
    assert _count(any_db, action) == before + 1
    entry = api.call("interventions.log", {"id": cid})["result"][0]
    assert entry["status"] == "ok"
    assert "'it''s a test'" in entry["sql"]
