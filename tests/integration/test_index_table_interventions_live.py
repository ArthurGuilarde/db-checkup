"""Apagar índice duplicado, ANALYZE e VACUUM no ambiente de teste."""

from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from testenv.settings import SampleDatabase

TEST_INDEX = "idx_test_f044_dup"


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


def _connection(api: BridgeApi, db: SampleDatabase) -> int:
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
    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    assert api.call("connections.open", {"id": cid})["ok"] is True
    return cid


def _schema(db: SampleDatabase) -> str:
    return "public" if db.engine == "postgresql" else db.database


@pytest.fixture
def duplicate_index(any_db: SampleDatabase) -> Iterator[str]:
    """Um índice duplicado de idx_orders_customer, criado só para o teste."""
    session = _admin(any_db)
    try:
        if any_db.engine == "postgresql":
            session.fetch_all(f"DROP INDEX IF EXISTS public.{TEST_INDEX}")
            session.fetch_all(f"CREATE INDEX {TEST_INDEX} ON public.orders (customer_id)")
        else:
            exists = session.fetch_all(
                "SELECT COUNT(*) FROM information_schema.statistics "
                "WHERE table_schema = %s AND table_name = 'orders' AND index_name = %s",
                (any_db.database, TEST_INDEX),
            )[0][0]
            if exists:
                session.fetch_all(f"ALTER TABLE orders DROP INDEX {TEST_INDEX}")
            session.fetch_all(f"CREATE INDEX {TEST_INDEX} ON orders (customer_id)")
        yield TEST_INDEX
    finally:
        try:
            if any_db.engine == "postgresql":
                session.fetch_all(f"DROP INDEX IF EXISTS public.{TEST_INDEX}")
            else:
                exists = session.fetch_all(
                    "SELECT COUNT(*) FROM information_schema.statistics "
                    "WHERE table_schema = %s AND table_name = 'orders' AND index_name = %s",
                    (any_db.database, TEST_INDEX),
                )[0][0]
                if exists:
                    session.fetch_all(f"ALTER TABLE orders DROP INDEX {TEST_INDEX}")
        finally:
            session.close()


def _index(result: dict[str, Any], name: str) -> dict[str, Any] | None:
    found: dict[str, Any] | None = next(
        (i for i in result["inventory"]["indexes"] if i["name"] == name), None
    )
    return found


def test_drop_a_duplicate_index_and_recreate_it(
    any_db: SampleDatabase, duplicate_index: str
) -> None:
    api = BridgeApi()
    cid = _connection(api, any_db)
    try:
        before = api.call("inventory.tables_indexes", {"id": cid})["result"]
        index = _index(before, duplicate_index)
        assert index is not None
        assert index["backs_constraint"] is False
        assert duplicate_index in index["definition"]
        # o julgamento vem das regras: há achado de duplicado para o índice
        rules = {
            f["rule_id"].split(".", 1)[1]
            for f in before["findings"]
            if f["values"].get("index_name") == duplicate_index
        }
        assert rules & {"indexes.duplicate", "indexes.redundant"}
        pkey = next(i for i in before["inventory"]["indexes"] if i["is_primary"])
        assert pkey["backs_constraint"] is True

        params: dict[str, str] = {"schema": _schema(any_db), "index": duplicate_index}
        if any_db.engine == "mysql":
            params["table"] = "orders"
        intervention = f"{any_db.engine}.indexes.drop"
        preview = api.call(
            "interventions.preview", {"id": cid, "intervention": intervention, "params": params}
        )["result"]
        expected = (
            f'DROP INDEX CONCURRENTLY "public"."{duplicate_index}"'
            if any_db.engine == "postgresql"
            else f"ALTER TABLE `{any_db.database}`.`orders` DROP INDEX `{duplicate_index}`"
        )
        assert preview["sql"] == expected
        res = api.call(
            "interventions.run",
            {"id": cid, "intervention": intervention, "params": params, "confirmed": True},
        )
        assert res["ok"] is True, res
        after = api.call("inventory.tables_indexes", {"id": cid})["result"]
        assert _index(after, duplicate_index) is None

        # o comando mostrado antes de apagar recria o índice
        session = _admin(any_db)
        try:
            session.fetch_all(index["definition"])
        finally:
            session.close()
        again = api.call("inventory.tables_indexes", {"id": cid})["result"]
        recreated = _index(again, duplicate_index)
        assert recreated is not None
        assert recreated["columns"] == index["columns"]
    finally:
        api.call("connections.close", {"id": cid})


def test_analyze_and_vacuum_a_postgres_table(pg_db: SampleDatabase) -> None:
    api = BridgeApi()
    cid = _connection(api, pg_db)
    try:
        for action in ("analyze", "vacuum"):
            res = api.call(
                "interventions.run",
                {
                    "id": cid,
                    "intervention": f"postgresql.tables.{action}",
                    "params": {"schema": "public", "table": "orders"},
                    "confirmed": True,
                },
            )
            assert res["ok"] is True, res
            assert res["result"]["entry"]["status"] == "ok"
        session = _admin(pg_db)
        try:
            deadline = time.monotonic() + 5
            while True:
                row = session.fetch_all(
                    "SELECT last_analyze IS NOT NULL, last_vacuum IS NOT NULL "
                    "FROM pg_stat_user_tables WHERE schemaname = 'public' AND relname = 'orders'"
                )[0]
                if all(row) or time.monotonic() > deadline:
                    break
                time.sleep(0.2)
            assert row == (True, True)
        finally:
            session.close()
    finally:
        api.call("connections.close", {"id": cid})


def test_vacuum_is_postgres_only_and_mysql_has_analyze_and_optimize(
    mysql_db: SampleDatabase,
) -> None:
    api = BridgeApi()
    ids = [i["id"] for i in api.call("interventions.list", {"engine": "mysql"})["result"]]
    assert "mysql.tables.vacuum" not in ids
    assert {"mysql.tables.analyze", "mysql.tables.optimize", "mysql.indexes.drop"} <= set(ids)


def test_analyze_and_optimize_a_mysql_table(mysql_db: SampleDatabase) -> None:
    api = BridgeApi()
    cid = _connection(api, mysql_db)
    try:
        for action in ("analyze", "optimize"):
            res = api.call(
                "interventions.run",
                {
                    "id": cid,
                    "intervention": f"mysql.tables.{action}",
                    "params": {"schema": mysql_db.database, "table": "orders"},
                    "confirmed": True,
                },
            )
            assert res["ok"] is True, res
            entry = res["result"]["entry"]
            assert entry["status"] == "ok", entry
            assert action.upper() in entry["sql"]
    finally:
        api.call("connections.close", {"id": cid})
