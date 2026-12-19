"""Executar o comando sugerido de um achado no PostgreSQL 17 e no MySQL 8."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from testenv.settings import SampleDatabase

TEST_INDEX = "idx_test_findings_dup"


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


def _drop_statement(db: SampleDatabase) -> str:
    if db.engine == "postgresql":
        return f'DROP INDEX CONCURRENTLY "public"."{TEST_INDEX}";'
    return f"ALTER TABLE `{db.database}`.`orders` DROP INDEX `{TEST_INDEX}`;"


def _exists(db: SampleDatabase) -> bool:
    session = _admin(db)
    try:
        if db.engine == "postgresql":
            sql = "SELECT COUNT(*) FROM pg_indexes WHERE indexname = %s"
            return bool(session.fetch_all(sql, (TEST_INDEX,))[0][0])
        sql = (
            "SELECT COUNT(*) FROM information_schema.statistics "
            "WHERE table_schema = %s AND index_name = %s"
        )
        return bool(session.fetch_all(sql, (db.database, TEST_INDEX))[0][0])
    finally:
        session.close()


def test_read_finding_runs_in_a_read_only_session(any_db: SampleDatabase) -> None:
    api = BridgeApi()
    cid = _connection(api, any_db)
    try:
        res = api.call(
            "findings.run", {"id": cid, "statements": ["SELECT 1 AS um"], "confirmed": True}
        )
        assert res["ok"] is True, res
        assert res["result"]["kind"] == "read"
        assert res["result"]["results"][0]["rows"] == [[1]]
    finally:
        api.call("connections.close", {"id": cid})


def test_write_finding_drops_the_duplicate_index_and_is_logged(
    any_db: SampleDatabase, duplicate_index: str
) -> None:
    api = BridgeApi()
    cid = _connection(api, any_db)
    try:
        assert _exists(any_db)
        statement = _drop_statement(any_db)
        preview = api.call("findings.preview", {"id": cid, "statements": [statement]})["result"]
        assert preview["kind"] == "write"
        assert preview["blocked"] is False
        res = api.call("findings.run", {"id": cid, "statements": [statement]})
        assert res["error"]["code"] == "confirmation_required"
        assert _exists(any_db)
        res = api.call(
            "findings.run",
            {"id": cid, "statements": [statement], "rule_id": "dup", "confirmed": True},
        )
        assert res["ok"] is True, res
        assert res["result"]["entry"]["status"] == "ok"
        assert not _exists(any_db)
        log = api.call("interventions.log", {"id": cid})["result"]
        assert log[0]["intervention_id"] == "finding:dup"
        assert log[0]["sql"] == statement
    finally:
        api.call("connections.close", {"id": cid})


def test_write_finding_is_refused_in_safe_mode(
    any_db: SampleDatabase, duplicate_index: str
) -> None:
    api = BridgeApi()
    cid = _connection(api, any_db)
    api.call("connections.set_safe_mode", {"id": cid, "enabled": True})
    try:
        res = api.call(
            "findings.run",
            {"id": cid, "statements": [_drop_statement(any_db)], "confirmed": True},
        )
        assert res["error"]["code"] == "safe_mode_on"
        assert _exists(any_db)
    finally:
        api.call("connections.close", {"id": cid})


def test_database_refusal_comes_back_as_a_result(any_db: SampleDatabase) -> None:
    api = BridgeApi()
    cid = _connection(api, any_db)
    try:
        res = api.call(
            "findings.run",
            {"id": cid, "statements": ["DROP TABLE nao_existe_findings"], "confirmed": True},
        )
        assert res["ok"] is True, res
        assert res["result"]["results"][0]["error"] is not None
        assert res["result"]["entry"]["status"] == "error"
    finally:
        api.call("connections.close", {"id": cid})
