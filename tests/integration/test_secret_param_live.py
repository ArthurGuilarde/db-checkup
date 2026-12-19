"""Parâmetro secreto contra PostgreSQL e MySQL de verdade: senha com aspas, barra
invertida e `%`, hash SCRAM no PostgreSQL e login com a senha definida. Papéis `secret_*`."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, open_session
from dbcheckup.interventions import Intervention, Param, register, unregister
from testenv.settings import SampleDatabase

TEXTS = {"pt": "Muda a senha", "en": "Changes the password"}
SECRET = "Pa'ss\"w\\o%rd_Zq7_secret"
ROLE = "secret_user"


def _admin(db: SampleDatabase) -> ConnectionParams:
    return ConnectionParams(
        engine=db.engine,  # type: ignore[arg-type]
        host=db.host,
        port=db.port,
        username=db.user,
        password=db.password,
        database=db.database,
        read_only=False,
    )


def _exec(db: SampleDatabase, sql: str) -> list[tuple[object, ...]]:
    session = open_session(_admin(db))
    try:
        return session.fetch_all(sql)
    finally:
        session.close()


@pytest.fixture
def item(any_db: SampleDatabase) -> Iterator[Intervention]:
    if any_db.engine == "postgresql":
        _exec(any_db, f'DROP ROLE IF EXISTS "{ROLE}"')
        _exec(any_db, f'CREATE ROLE "{ROLE}" LOGIN')
        sql, params = (
            "ALTER ROLE {role:ident} PASSWORD {password:secret}",
            (Param("role", "ident"), Param("password", "secret")),
        )
    else:
        _exec(any_db, f"DROP USER IF EXISTS '{ROLE}'@'%'")
        _exec(any_db, f"CREATE USER '{ROLE}'@'%' IDENTIFIED BY 'x'")
        sql, params = (
            "ALTER USER {role:text}@'%' IDENTIFIED BY {password:secret}",
            (Param("role", "text"), Param("password", "secret")),
        )
    declared = register(
        Intervention(
            id=f"test.secret.{any_db.engine}",
            engine="postgresql" if any_db.engine == "postgresql" else "mysql",
            title=TEXTS,
            description=TEXTS,
            effect=TEXTS,
            sql=sql,
            params=params,
        )
    )
    yield declared
    unregister(declared.id)
    if any_db.engine == "postgresql":
        _exec(any_db, f'DROP ROLE IF EXISTS "{ROLE}"')
    else:
        _exec(any_db, f"DROP USER IF EXISTS '{ROLE}'@'%'")


def test_password_is_set_and_never_leaks(
    any_db: SampleDatabase,
    item: Intervention,
    isolated_config: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Com banco real."""
    caplog.set_level(logging.DEBUG)
    api = BridgeApi()
    form = {
        "name": "Teste",
        "engine": item.engine,
        "host": any_db.host,
        "port": any_db.port,
        "username": any_db.user,
        "database": any_db.database,
    }
    cid = api.call("connections.create", {"connection": form, "password": any_db.password})[
        "result"
    ]["id"]
    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    args = {
        "id": cid,
        "intervention": item.id,
        "params": {"role": ROLE, "password": SECRET},
    }
    preview = api.call("interventions.preview", args)
    assert "Zq7" not in preview["result"]["sql"]
    assert "'***'" in preview["result"]["sql"]
    res = api.call("interventions.run", {**args, "confirmed": True})
    assert res["ok"] is True, res

    # a senha definida funciona no login (aspas, barra e % chegaram intactas)
    login = ConnectionParams(
        engine=any_db.engine,  # type: ignore[arg-type]
        host=any_db.host,
        port=any_db.port,
        username=ROLE,
        password=SECRET,
        database=any_db.database if any_db.engine == "postgresql" else "",
    )
    session = open_session(login)
    session.close()

    if any_db.engine == "postgresql":
        stored = _exec(any_db, f"SELECT rolpassword FROM pg_authid WHERE rolname = '{ROLE}'")
        assert str(stored[0][0]).startswith("SCRAM-SHA-256$")

    entry = api.call("interventions.log", {"id": cid})["result"][0]
    assert "'***'" in entry["sql"]
    blob = b"".join(p.read_bytes() for p in isolated_config.rglob("*") if p.is_file())
    assert b"Zq7_secret" not in blob
    assert "Zq7_secret" not in caplog.text
    assert "Zq7_secret" not in str(res) + str(entry)
