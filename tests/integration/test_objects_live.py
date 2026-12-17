"""Objetos por usuário contra o ambiente de teste."""

from __future__ import annotations

from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from dbcheckup.server import read_objects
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


def test_postgres_objects_exact_databases_or_explains(pg_db: SampleDatabase) -> None:
    session = _session(pg_db)
    try:
        result = read_objects(session)
    finally:
        session.close()
    assert result["engine"] == "postgresql"
    if result["available"]:
        assert result["sources"] == ["pg_stat_statements"]
        for user in result["users"]:
            for item in user["objects"]:
                assert item["source"] == ("exact" if item["kind"] == "database" else "approximate")
    else:
        assert result["reason"] in ("pgss_missing", "pgss_unreadable")
        assert "pg_stat_statements" in (result["howto"] or "")
        assert result["users"] == []


def test_mysql_objects_digest_shared_and_consumer_state(mysql_db: SampleDatabase) -> None:
    session = _session(mysql_db)
    try:
        result = read_objects(session)
    finally:
        session.close()
    assert result["engine"] == "mysql"
    assert result["available"], result["reason"]
    assert all(o["source"] in ("exact", "approximate") for o in result["shared"])
    if result["reason"] == "consumer_off":
        assert result["users"] == []
        assert "events_statements_history_long" in (result["howto"] or "")
    else:
        assert result["sampled"] is True
