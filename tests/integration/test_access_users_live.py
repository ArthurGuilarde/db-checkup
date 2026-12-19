"""Intervenções de usuário contra o ambiente de teste, com objetos de prefixo usr_."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import replace
from typing import Any

import psycopg
import pymysql
import pytest

from dbcheckup.access.roles import INACTIVE_MARK, read_access_roles
from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, DbAccessError, Session, open_session
from testenv.settings import SampleDatabase

USER = "usr_usuario"
GROUP = "usr_grupo"
MYSQL_ROOT = "root"
PASSWORD = "Se'nh\\a1"
NEW_PASSWORD = "outra-Senha2"


def _params(db: SampleDatabase, user: str, password: str) -> ConnectionParams:
    return ConnectionParams(
        engine=db.engine,  # type: ignore[arg-type]
        host=db.host,
        port=db.port,
        username=user,
        password=password,
        database="" if db.engine == "mysql" else db.database,
        read_only=False,
        inherit_timeouts=True,
    )


def _session(db: SampleDatabase, user: str | None = None) -> Session:
    return open_session(_params(db, user or db.user, db.password))


def _can_login(db: SampleDatabase, user: str, password: str) -> bool:
    try:
        open_session(_params(db, user, password)).close()
    except DbAccessError:
        return False
    return True


class _Outside:
    """Sessão do usuário aberta por fora do app (o app não conta como 'própria' as de terceiros)."""

    def __init__(self, db: SampleDatabase, user: str, password: str) -> None:
        if db.engine == "postgresql":
            self._conn: Any = psycopg.connect(
                host=db.host, port=db.port, user=user, password=password, dbname=db.database
            )
        else:
            self._conn = pymysql.connect(host=db.host, port=db.port, user=user, password=password)

    def one(self) -> int:
        cur = self._conn.cursor()
        cur.execute("SELECT 1")
        return int(cur.fetchone()[0])

    def close(self) -> None:
        self._conn.close()


def _connection(api: BridgeApi, db: SampleDatabase, user: str | None = None) -> int:
    form = {
        "name": f"Usuarios {user or db.user}",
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


def _run(
    api: BridgeApi, cid: int, intervention: str, params: Mapping[str, object]
) -> dict[str, Any]:
    return api.call(
        "interventions.run",
        {"id": cid, "intervention": intervention, "params": params, "confirmed": True},
    )


def _preview(
    api: BridgeApi, cid: int, intervention: str, params: Mapping[str, object]
) -> dict[str, Any]:
    return api.call(
        "interventions.preview", {"id": cid, "intervention": intervention, "params": params}
    )


def _admin(db: SampleDatabase) -> Session:
    return _session(db, MYSQL_ROOT if db.engine == "mysql" else None)


def _account(db: SampleDatabase, host: str = "") -> dict[str, Any] | None:
    params = replace(_params(db, admin_user(db), db.password), read_only=True)
    reader = open_session(params)
    try:
        users = read_access_roles(reader)["users"]
    finally:
        reader.close()
    return next((dict(u) for u in users if u["name"] == USER and u["host"] == host), None)


def admin_user(db: SampleDatabase) -> str:
    return MYSQL_ROOT if db.engine == "mysql" else db.user


def _pg_comment(db: SampleDatabase) -> str | None:
    admin = _admin(db)
    try:
        rows = admin.fetch_all(
            "SELECT shobj_description(oid, 'pg_authid') FROM pg_roles WHERE rolname = %s", (USER,)
        )
    finally:
        admin.close()
    return rows[0][0] if rows else None


def _clean(db: SampleDatabase) -> None:
    admin = _admin(db)
    try:
        if db.engine == "postgresql":
            for role in (USER, GROUP):
                admin.fetch_all(f'DROP ROLE IF EXISTS "{role}"')
        else:
            admin.fetch_all(f"DROP ROLE IF EXISTS '{GROUP}'")
            admin.fetch_all(f"DROP USER IF EXISTS '{USER}'@'%'")
            admin.fetch_all(f"DROP USER IF EXISTS '{USER}'@'10.%'")
    finally:
        admin.close()


@pytest.fixture
def pg_clean(pg_db: SampleDatabase) -> Iterator[SampleDatabase]:
    _clean(pg_db)
    yield pg_db
    _clean(pg_db)


@pytest.fixture
def mysql_clean(mysql_db: SampleDatabase) -> Iterator[SampleDatabase]:
    _clean(mysql_db)
    yield mysql_db
    _clean(mysql_db)


def _logged(api: BridgeApi, cid: int) -> str:
    return " ".join(
        f"{e['sql']} {e['result']}" for e in api.call("interventions.log", {"id": cid})["result"]
    )


def test_postgres_user_lifecycle(pg_clean: SampleDatabase) -> None:
    """No PostgreSQL."""
    db = pg_clean
    api = BridgeApi()
    cid = _connection(api, db)
    who = {"role": USER}
    res = _run(api, cid, "postgresql.access.user.create", {**who, "password": PASSWORD})
    assert res["ok"] is True, res
    assert res["result"]["steps"][0]["sql"] == f"CREATE ROLE \"{USER}\" LOGIN PASSWORD '***'"
    assert _can_login(db, USER, PASSWORD)
    assert _account(db)["inactive"] is False  # type: ignore[index]
    # a senha nunca vai ao histórico
    assert PASSWORD not in _logged(api, cid)

    # um comentário que já existe é preservado ao inativar e reativar
    admin = _admin(db)
    try:
        admin.fetch_all(f"COMMENT ON ROLE \"{USER}\" IS 'usuario da loja'")
    finally:
        admin.close()
    live = _Outside(db, USER, PASSWORD)
    try:
        preview = _preview(api, cid, "postgresql.access.user.disable", who)["result"]
        assert len(preview["open_sessions"]) >= 1
        res = _run(api, cid, "postgresql.access.user.disable", who)
        assert res["ok"] is True, res
        change = res["result"]["change"]
        assert (change["before"], change["after"], change["scope"]) == (
            "active",
            "inactive",
            "user",
        )
        # a sessão aberta segue viva, mas não dá para entrar de novo
        assert live.one() == 1
    finally:
        live.close()
    assert not _can_login(db, USER, PASSWORD)
    assert _pg_comment(db) == f"{INACTIVE_MARK} usuario da loja"
    row = _account(db)
    assert row is not None
    assert (row["kind"], row["inactive"]) == ("user", True)
    # inativar de novo não repete a marca
    assert _run(api, cid, "postgresql.access.user.disable", who)["ok"] is True
    assert _pg_comment(db) == f"{INACTIVE_MARK} usuario da loja"

    res = _run(api, cid, "postgresql.access.user.enable", who)
    assert res["result"]["change"]["after"] == "active"
    assert _pg_comment(db) == "usuario da loja"
    assert _can_login(db, USER, PASSWORD)

    # sem comentário antes, volta a não ter comentário depois
    admin = _admin(db)
    try:
        admin.fetch_all(f'COMMENT ON ROLE "{USER}" IS NULL')
    finally:
        admin.close()
    assert _run(api, cid, "postgresql.access.user.disable", who)["ok"] is True
    assert _pg_comment(db) == INACTIVE_MARK
    assert _run(api, cid, "postgresql.access.user.enable", who)["ok"] is True
    assert _pg_comment(db) is None


def test_postgres_reset_password(pg_clean: SampleDatabase) -> None:
    """ALTER ROLE ... PASSWORD, sem a senha no histórico."""
    db = pg_clean
    api = BridgeApi()
    cid = _connection(api, db)
    who = {"role": USER}
    assert _run(api, cid, "postgresql.access.user.create", {**who, "password": PASSWORD})["ok"]
    res = _run(api, cid, "postgresql.access.user.reset_password", {**who, "password": NEW_PASSWORD})
    assert res["ok"] is True, res
    assert not _can_login(db, USER, PASSWORD)
    assert _can_login(db, USER, NEW_PASSWORD)
    assert NEW_PASSWORD not in _logged(api, cid)


def test_postgres_password_expiry(pg_clean: SampleDatabase) -> None:
    """VALID UNTIL com data e 'infinity', antes e depois."""
    db = pg_clean
    api = BridgeApi()
    cid = _connection(api, db)
    who = {"role": USER}
    assert _run(api, cid, "postgresql.access.user.create", {**who, "password": "abc"})["ok"]
    res = _run(
        api, cid, "postgresql.access.user.password_expiry_set", {**who, "valid_until": "2031-05-04"}
    )
    assert res["ok"] is True, res
    change = res["result"]["change"]
    assert change["before"] == "no_expiry"
    assert change["after"].startswith("2031-05-04")
    past = {**who, "valid_until": "2020-01-01"}
    assert _run(api, cid, "postgresql.access.user.password_expiry_set", past)["ok"]
    assert not _can_login(db, USER, "abc")
    row = _account(db)
    assert row is not None
    assert row["password"]["state"] == "expired"
    res = _run(api, cid, "postgresql.access.user.password_expiry_clear", who)
    assert res["result"]["change"]["after"] == "no_expiry"
    assert _can_login(db, USER, "abc")
    bad = _run(
        api, cid, "postgresql.access.user.password_expiry_set", {**who, "valid_until": "ontem"}
    )
    assert bad["ok"] is False


def test_postgres_create_in_group_and_guards(pg_clean: SampleDatabase) -> None:
    """Já entra no grupo; modo seguro e confirmação."""
    db = pg_clean
    admin = _admin(db)
    try:
        admin.fetch_all(f'CREATE ROLE "{GROUP}" NOLOGIN')
    finally:
        admin.close()
    api = BridgeApi()
    cid = _connection(api, db)
    params = {"role": USER, "password": "abc", "group": GROUP}
    res = _run(api, cid, "postgresql.access.user.create_in_group", params)
    assert res["ok"] is True, res
    assert [s["sql"] for s in res["result"]["steps"]] == [
        f"CREATE ROLE \"{USER}\" LOGIN PASSWORD '***'",
        f'GRANT "{GROUP}" TO "{USER}"',
    ]
    row = _account(db)
    assert row is not None
    assert row["groups"] == [GROUP]
    api.call("connections.set_safe_mode", {"id": cid, "enabled": True})
    blocked = _run(api, cid, "postgresql.access.user.disable", {"role": USER})
    assert blocked["error"]["code"] == "safe_mode_on"
    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    unconfirmed = api.call(
        "interventions.run",
        {"id": cid, "intervention": "postgresql.access.user.disable", "params": {"role": USER}},
    )
    assert unconfirmed["error"]["code"] == "confirmation_required"
    assert _account(db)["inactive"] is False  # type: ignore[index]


def test_mysql_user_lifecycle(mysql_clean: SampleDatabase) -> None:
    """No MySQL."""
    db = mysql_clean
    api = BridgeApi()
    cid = _connection(api, db, MYSQL_ROOT)
    who = {"user": USER, "host": "%"}
    res = _run(api, cid, "mysql.access.user.create", {**who, "password": PASSWORD})
    assert res["ok"] is True, res
    assert res["result"]["steps"][0]["sql"] == f"CREATE USER '{USER}'@'%' IDENTIFIED BY '***'"
    assert _can_login(db, USER, PASSWORD)
    assert PASSWORD not in _logged(api, cid)

    live = _Outside(db, USER, PASSWORD)
    try:
        preview = _preview(api, cid, "mysql.access.user.disable", who)["result"]
        assert len(preview["open_sessions"]) >= 1
        res = _run(api, cid, "mysql.access.user.disable", who)
        assert res["ok"] is True, res
        change = res["result"]["change"]
        assert (change["before"], change["after"]) == ("active", "inactive")
        assert live.one() == 1
    finally:
        live.close()
    assert not _can_login(db, USER, PASSWORD)
    row = _account(db, "%")
    assert row is not None
    assert row["inactive"] is True
    res = _run(api, cid, "mysql.access.user.enable", who)
    assert res["result"]["change"]["after"] == "active"
    assert _can_login(db, USER, PASSWORD)

    res = _run(api, cid, "mysql.access.user.reset_password", {**who, "password": NEW_PASSWORD})
    assert res["ok"] is True, res
    assert not _can_login(db, USER, PASSWORD)
    assert _can_login(db, USER, NEW_PASSWORD)
    assert NEW_PASSWORD not in _logged(api, cid)


def test_mysql_password_expiry(mysql_clean: SampleDatabase) -> None:
    """PASSWORD EXPIRE INTERVAL / NEVER / agora."""
    db = mysql_clean
    api = BridgeApi()
    cid = _connection(api, db, MYSQL_ROOT)
    who = {"user": USER, "host": "%"}
    assert _run(api, cid, "mysql.access.user.create", {**who, "password": "abc"})["ok"]
    res = _run(api, cid, "mysql.access.user.password_expiry_set", {**who, "days": 30})
    assert res["ok"] is True, res
    admin = _admin(db)
    try:
        lifetime = admin.fetch_all(
            "SELECT password_lifetime FROM mysql.user WHERE User = %s AND Host = '%%'", (USER,)
        )
        assert int(lifetime[0][0]) == 30
    finally:
        admin.close()
    res = _run(api, cid, "mysql.access.user.password_expiry_clear", who)
    assert res["ok"] is True, res
    admin = _admin(db)
    try:
        lifetime = admin.fetch_all(
            "SELECT password_lifetime FROM mysql.user WHERE User = %s AND Host = '%%'", (USER,)
        )
        assert int(lifetime[0][0]) == 0
    finally:
        admin.close()
    assert _run(api, cid, "mysql.access.user.password_expire_now", who)["ok"] is True
    row = _account(db, "%")
    assert row is not None
    assert row["password"]["state"] == "expired"


def test_mysql_create_with_host_and_group(mysql_clean: SampleDatabase) -> None:
    """Host da conta e grupo na mesma intervenção."""
    db = mysql_clean
    admin = _admin(db)
    try:
        admin.fetch_all(f"CREATE ROLE '{GROUP}'")
    finally:
        admin.close()
    api = BridgeApi()
    cid = _connection(api, db, MYSQL_ROOT)
    params = {"user": USER, "host": "10.%", "password": "abc", "group": GROUP}
    res = _run(api, cid, "mysql.access.user.create_in_group", params)
    assert res["ok"] is True, res
    assert [s["sql"] for s in res["result"]["steps"]] == [
        f"CREATE USER '{USER}'@'10.%' IDENTIFIED BY '***'",
        f"GRANT '{GROUP}' TO '{USER}'@'10.%'",
        f"SET DEFAULT ROLE ALL TO '{USER}'@'10.%'",
    ]
    row = _account(db, "10.%")
    assert row is not None
    assert row["groups"] == [GROUP]
    api.call("connections.set_safe_mode", {"id": cid, "enabled": True})
    blocked = _run(api, cid, "mysql.access.user.disable", {"user": USER, "host": "10.%"})
    assert blocked["error"]["code"] == "safe_mode_on"
