"""Consultas mais pesadas contra o ambiente de teste."""

from __future__ import annotations

from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from dbcheckup.queries import read_heavy_queries
from testenv.settings import SampleDatabase


def _session(db: SampleDatabase) -> Session:
    return open_session(
        ConnectionParams(
            engine="postgresql" if db.engine == "postgresql" else "mysql",
            host=db.host,
            port=db.port,
            username=db.user,
            password=db.password,
            database=db.database,
            read_only=True,
        )
    )


def test_top_queries_available_or_explains(any_db: SampleDatabase) -> None:
    """Devolve o ranking ordenado ou diz o que falta."""
    session = _session(any_db)
    try:
        # uma consulta com nome próprio para ter o que achar
        session.fetch_all("SELECT count(*) FROM orders")
        result = read_heavy_queries(session, sort="calls", limit=5)
    finally:
        session.close()
    assert result["accumulated"] is True
    if result["available"]:
        assert 0 < len(result["queries"]) <= 5
        calls = [q["calls"] for q in result["queries"]]
        assert calls == sorted(calls, reverse=True)
        assert result["since"] is None or result["since"] <= result["until"]
    else:
        assert result["reason"] in (
            "pgss_missing",
            "pgss_needs_restart",
            "pgss_unreadable",
            "digest_off",
            "permission_denied",
            "not_available",
        )
        assert result["queries"] == []


def test_table_filter_only_returns_queries_that_touch_it(any_db: SampleDatabase) -> None:
    session = _session(any_db)
    try:
        session.fetch_all("SELECT count(*) FROM orders")
        result = read_heavy_queries(session, table="orders", limit=20)
    finally:
        session.close()
    for query in result["queries"]:
        assert "orders" in {t["name"].lower() for t in query["tables"]}


def test_schema_filter_only_returns_queries_of_that_schema(any_db: SampleDatabase) -> None:
    """só consultas do banco/schema pedido, e ele aparece no seletor."""
    session = _session(any_db)
    try:
        session.fetch_all("SELECT count(*) FROM orders")
        everything = read_heavy_queries(session, sort="calls", limit=200)
        result = read_heavy_queries(session, sort="calls", limit=200, schema=any_db.database)
        nothing = read_heavy_queries(session, limit=200, schema="schema_que_nao_existe")
    finally:
        session.close()
    if not result["available"]:
        return
    wanted = any_db.database.lower()
    assert wanted in [s.lower() for s in everything["schemas"]]
    assert result["queries"]
    for query in result["queries"]:
        assert query["schema"].lower() == wanted or wanted in {
            t["schema"].lower() for t in query["tables"]
        }
    assert result["matched"] <= everything["matched"]
    assert nothing["queries"] == []
