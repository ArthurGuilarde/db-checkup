"""Relatório por aba contra PostgreSQL e MySQL reais, com e sem privilégio de admin."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import psycopg
import pymysql
import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.report import TABS
from testenv.settings import SampleDatabase

LIMITED_USER = "dbcheckup_limited"


def _admin(db: SampleDatabase) -> Any:
    if db.engine == "postgresql":
        return psycopg.connect(
            host=db.host,
            port=db.port,
            user=db.user,
            password=db.password,
            dbname=db.database,
            autocommit=True,
        )
    return pymysql.connect(
        host=db.host,
        port=db.port,
        user="root",
        password=db.password,
        database=db.database,
        autocommit=True,
    )


@pytest.fixture
def limited_user(any_db: SampleDatabase) -> Iterator[str]:
    """Usuário só com LOGIN e leitura do banco de exemplo: sem papéis de monitoramento."""
    conn = _admin(any_db)
    cur = conn.cursor()
    postgres = any_db.engine == "postgresql"

    def drop() -> None:
        if postgres:
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (LIMITED_USER,))
            if cur.fetchone():
                cur.execute(f"DROP OWNED BY {LIMITED_USER}")
                cur.execute(f"DROP ROLE {LIMITED_USER}")
        else:
            cur.execute(f"DROP USER IF EXISTS '{LIMITED_USER}'@'%'")

    drop()
    if postgres:
        cur.execute(f"CREATE ROLE {LIMITED_USER} LOGIN PASSWORD 'limited'")
        cur.execute(f"GRANT CONNECT ON DATABASE shop TO {LIMITED_USER}")
        cur.execute(f"GRANT USAGE ON SCHEMA public TO {LIMITED_USER}")
        cur.execute(f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {LIMITED_USER}")
    else:
        cur.execute(f"CREATE USER '{LIMITED_USER}'@'%' IDENTIFIED BY 'limited'")
        cur.execute(f"GRANT SELECT ON shop.* TO '{LIMITED_USER}'@'%'")
    try:
        yield LIMITED_USER
    finally:
        drop()
        conn.close()


def _connection(api: BridgeApi, db: SampleDatabase, user: str, password: str) -> int:
    form = {
        "name": f"Relatório {user}",
        "engine": db.engine,
        "host": db.host,
        "port": db.port,
        "username": user,
        "database": db.database,
    }
    res = api.call("connections.create", {"connection": form, "password": password})
    return int(res["result"]["id"])


@pytest.mark.parametrize("tab", TABS)
def test_report_for_every_tab(any_db: SampleDatabase, tab: str) -> None:
    api = BridgeApi()
    cid = _connection(api, any_db, any_db.user, any_db.password)
    res = api.call("report.build", {"id": cid, "tab": tab})
    assert res["ok"] is True, res
    md = res["result"]["markdown"]
    assert md.startswith("# Relatório do DB-Checkup")
    assert "Servidor" in md
    assert '"password"' not in md


def test_report_with_a_user_without_admin_privileges(
    any_db: SampleDatabase, limited_user: str
) -> None:
    api = BridgeApi()
    cid = _connection(api, any_db, limited_user, "limited")
    for tab in TABS:
        res = api.call("report.build", {"id": cid, "tab": tab})
        assert res["ok"] is True, (tab, res)
        assert res["result"]["markdown"].startswith("# Relatório do DB-Checkup")
    # as abas que dependem de leitura que o usuário não tem dizem o que ficou sem ler
    clients = api.call("report.build", {"id": cid, "tab": "clients"})["result"]
    assert (
        "Sessões conectadas" in clients["markdown"]
        or "O que não foi possível ler" in clients["markdown"]
    )


def test_report_without_password_asks_for_it(any_db: SampleDatabase) -> None:
    api = BridgeApi()
    form = {
        "name": "sem senha",
        "engine": any_db.engine,
        "host": any_db.host,
        "port": any_db.port,
        "username": any_db.user,
        "database": any_db.database,
    }
    cid = int(
        api.call("connections.create", {"connection": form, "save_password": False})["result"]["id"]
    )
    res = api.call("report.build", {"id": cid, "tab": "overview"})
    assert res["ok"] is False
    assert res["error"]["code"] == "password_required"


def test_limited_user_report_says_what_it_could_not_read(
    any_db: SampleDatabase, limited_user: str
) -> None:
    api = BridgeApi()
    cid = _connection(api, any_db, limited_user, "limited")
    md = api.call("report.build", {"id": cid, "tab": "overview"})["result"]["markdown"]
    if any_db.engine == "mysql":  # sem SELECT em performance_schema e sys
        assert "O que não foi possível ler" in md
        assert "só o que o usuário da conexão conseguiu ler" in md
    else:  # o PostgreSQL deixa um usuário comum ler o que as regras pedem
        assert "Achados" in md
