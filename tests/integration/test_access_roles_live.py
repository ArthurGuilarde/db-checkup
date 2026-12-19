"""Leitura de usuários e grupos contra os bancos do ambiente de teste."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from dbcheckup.access.roles import INACTIVE_MARK, read_access_roles
from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from testenv.settings import SampleDatabase

PREFIX = "role_"
MYSQL_ROOT = "root"


def _session(db: SampleDatabase, user: str | None = None, *, read_only: bool = False) -> Session:
    return open_session(
        ConnectionParams(
            engine=db.engine,  # type: ignore[arg-type]
            host=db.host,
            port=db.port,
            username=user or db.user,
            password=db.password,
            database=db.database,
            read_only=read_only,
        )
    )


@pytest.fixture
def pg_roles(pg_db: SampleDatabase) -> Iterator[SampleDatabase]:
    names = [f"{PREFIX}ana", f"{PREFIX}velho", f"{PREFIX}grupo"]
    admin = _session(pg_db)
    try:
        for name in names:
            admin.fetch_all(f'DROP ROLE IF EXISTS "{name}"')
        admin.fetch_all(f'CREATE ROLE "{PREFIX}grupo" NOLOGIN')
        admin.fetch_all(
            f'CREATE ROLE "{PREFIX}ana" LOGIN VALID UNTIL \'2020-01-01\' IN ROLE "{PREFIX}grupo"'
        )
        admin.fetch_all(f'CREATE ROLE "{PREFIX}velho" NOLOGIN')
        admin.fetch_all(f"COMMENT ON ROLE \"{PREFIX}velho\" IS 'ex {INACTIVE_MARK}'")
    finally:
        admin.close()
    yield pg_db
    admin = _session(pg_db)
    try:
        for name in names:
            admin.fetch_all(f'DROP ROLE IF EXISTS "{name}"')
    finally:
        admin.close()


def test_postgres_roles_live(pg_roles: SampleDatabase) -> None:
    """No PostgreSQL."""
    reader = _session(pg_roles, read_only=True)
    try:
        info = read_access_roles(reader)
    finally:
        reader.close()
    users = {u["name"]: u for u in info["users"]}
    groups = {g["name"]: g for g in info["groups"]}
    assert users[f"{PREFIX}ana"]["password"]["state"] == "expired"
    assert users[f"{PREFIX}ana"]["groups"] == [f"{PREFIX}grupo"]
    assert users[f"{PREFIX}velho"]["inactive"] is True
    assert groups[f"{PREFIX}grupo"]["members"] == [f"{PREFIX}ana"]
    assert f"{PREFIX}velho" not in groups


@pytest.fixture
def mysql_accounts(mysql_db: SampleDatabase) -> Iterator[SampleDatabase]:
    stmts = [
        f"CREATE ROLE '{PREFIX}grupo'@'%'",
        f"CREATE USER '{PREFIX}ana'@'%' IDENTIFIED BY 'x' PASSWORD EXPIRE INTERVAL 30 DAY",
        f"CREATE USER '{PREFIX}velho'@'%' IDENTIFIED BY 'x' ACCOUNT LOCK",
        f"GRANT '{PREFIX}grupo'@'%' TO '{PREFIX}ana'@'%'",
    ]
    cleanup = [
        f"DROP USER IF EXISTS '{PREFIX}ana'@'%', '{PREFIX}velho'@'%'",
        f"DROP ROLE IF EXISTS '{PREFIX}grupo'@'%'",
    ]
    admin = _session(mysql_db, MYSQL_ROOT)
    try:
        for sql in cleanup + stmts:
            admin.fetch_all(sql)
    finally:
        admin.close()
    yield mysql_db
    admin = _session(mysql_db, MYSQL_ROOT)
    try:
        for sql in cleanup:
            admin.fetch_all(sql)
    finally:
        admin.close()


def test_mysql_accounts_live(mysql_accounts: SampleDatabase) -> None:
    """No MySQL."""
    reader = _session(mysql_accounts, MYSQL_ROOT, read_only=True)
    try:
        info = read_access_roles(reader)
    finally:
        reader.close()
    users = {u["name"]: u for u in info["users"]}
    groups = {g["name"]: g for g in info["groups"]}
    assert users[f"{PREFIX}ana"]["password"]["state"] == "valid"
    assert users[f"{PREFIX}ana"]["password"]["expires_at"] is not None
    assert users[f"{PREFIX}ana"]["groups"] == [f"{PREFIX}grupo"]
    assert users[f"{PREFIX}velho"]["inactive"] is True
    assert groups[f"{PREFIX}grupo"]["members"] == [f"{PREFIX}ana"]
    assert f"{PREFIX}grupo" not in users
