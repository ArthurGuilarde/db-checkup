"""O ambiente de teste tem o que os diagnósticos precisam achar."""

from __future__ import annotations

import time
from typing import Any

import psycopg
import pymysql

from testenv import scenarios
from testenv.settings import SampleDatabase

TABLES = {"categories", "customers", "products", "orders", "order_items", "audit_log"}


def _query(db: SampleDatabase, sql: str) -> list[tuple[Any, ...]]:
    if db.engine == "postgresql":
        with psycopg.connect(
            host=db.host,
            port=db.port,
            user=db.user,
            password=db.password,
            dbname=db.database,
            connect_timeout=5,
        ) as conn:
            return list(conn.execute(sql).fetchall())
    my = pymysql.connect(
        host=db.host,
        port=db.port,
        user=db.user,
        password=db.password,
        database=db.database,
        connect_timeout=5,
    )
    try:
        with my.cursor() as cursor:
            cursor.execute(sql)
            return list(cursor.fetchall())
    finally:
        my.close()


def test_postgres_sample_schema(pg_db: SampleDatabase) -> None:
    tables = {
        r[0] for r in _query(pg_db, "SELECT tablename FROM pg_tables WHERE schemaname='public'")
    }
    assert tables >= TABLES
    fks = _query(pg_db, "SELECT count(*) FROM pg_constraint WHERE contype = 'f'")[0][0]
    assert fks >= 5
    indexes = {
        r[0] for r in _query(pg_db, "SELECT indexname FROM pg_indexes WHERE tablename='orders'")
    }
    assert {"idx_orders_customer", "idx_orders_customer_dup"} <= indexes
    assert _query(pg_db, "SELECT count(*) FROM order_items")[0][0] > 10000


def test_mysql_sample_schema(mysql_db: SampleDatabase) -> None:
    tables = {
        r[0]
        for r in _query(
            mysql_db,
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'shop'",
        )
    }
    assert tables >= TABLES
    fks = _query(
        mysql_db,
        "SELECT count(*) FROM information_schema.referential_constraints "
        "WHERE constraint_schema = 'shop'",
    )[0][0]
    assert fks >= 5
    redundant = _query(
        mysql_db,
        "SELECT redundant_index_name FROM sys.schema_redundant_indexes "
        "WHERE table_schema = 'shop' AND table_name = 'orders'",
    )
    assert ("idx_orders_customer_dup",) in redundant or ("idx_orders_customer",) in redundant


def _waiting_sessions(db: SampleDatabase) -> int:
    if db.engine == "postgresql":
        sql = (
            "SELECT count(*) FROM pg_stat_activity "
            "WHERE application_name = 'dbcheckup-scenario-waiter' AND wait_event_type = 'Lock'"
        )
    else:
        sql = "SELECT count(*) FROM performance_schema.data_lock_waits"
    return int(_query(db, sql)[0][0])


def test_lock_scenario_creates_a_visible_wait(any_db: SampleDatabase) -> None:
    with scenarios.lock(any_db, seconds=30):
        deadline = time.monotonic() + 10
        while _waiting_sessions(any_db) == 0 and time.monotonic() < deadline:
            time.sleep(0.2)
        assert _waiting_sessions(any_db) >= 1
    deadline = time.monotonic() + 10
    while _waiting_sessions(any_db) > 0 and time.monotonic() < deadline:
        time.sleep(0.2)
    assert _waiting_sessions(any_db) == 0


def test_long_query_scenario_shows_a_running_session(any_db: SampleDatabase) -> None:
    if any_db.engine == "postgresql":
        sql = "SELECT count(*) FROM pg_stat_activity WHERE query LIKE 'SELECT pg_sleep%'"
    else:
        sql = "SELECT count(*) FROM information_schema.processlist WHERE info LIKE 'SELECT SLEEP%'"
    with scenarios.long_query(any_db, seconds=30):
        deadline = time.monotonic() + 10
        while int(_query(any_db, sql)[0][0]) == 0 and time.monotonic() < deadline:
            time.sleep(0.2)
        assert int(_query(any_db, sql)[0][0]) >= 1
