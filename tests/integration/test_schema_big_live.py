"""Banco com 300 tabelas: a leitura do esquema aguenta e devolve todas, com as relações."""

from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Any

import psycopg
import pymysql
import pytest

from dbcheckup.dbaccess import ConnectionParams, open_session
from dbcheckup.schema import read_schema
from testenv.settings import SampleDatabase

TABLES = 300


def _params(db: SampleDatabase) -> ConnectionParams:
    return ConnectionParams(
        engine="postgresql" if db.engine == "postgresql" else "mysql",
        host=db.host,
        port=db.port,
        username=db.user,
        password=db.password,
        database=db.database,
    )


def _admin_connection(db: SampleDatabase) -> Any:
    """Conexão de escrita só para montar os dados (a sessão do app é somente leitura)."""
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
        user=db.user,
        password=db.password,
        database=db.database,
        autocommit=True,
    )


@pytest.fixture
def big_tables(any_db: SampleDatabase) -> Iterator[SampleDatabase]:
    names = [f"big_t{i}" for i in range(TABLES)]
    conn = _admin_connection(any_db)
    cur = conn.cursor()
    try:
        for i, name in enumerate(names):
            ref = (
                "" if i == 0 else ", parent_id INT, FOREIGN KEY (parent_id) REFERENCES big_t0 (id)"
            )
            cur.execute(f"CREATE TABLE {name} (id INT PRIMARY KEY, label VARCHAR(40){ref})")
        yield any_db
    finally:
        for name in reversed(names):
            cur.execute(f"DROP TABLE IF EXISTS {name}")
        conn.close()


def test_300_tables_are_read_with_their_relations(big_tables: SampleDatabase) -> None:
    db = big_tables
    session = open_session(_params(db))
    try:
        started = time.monotonic()
        schema = read_schema(session)
        elapsed = time.monotonic() - started
    finally:
        session.close()
    big = [t for t in schema["tables"] if t["name"].startswith("big_t")]
    assert len(big) == TABLES
    assert sum(1 for r in schema["relations"] if r["parent_table"] == "big_t0") == TABLES - 1
    assert elapsed < 30
