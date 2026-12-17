"""Usuários e log de erros contra o ambiente de teste."""

from __future__ import annotations

from dbcheckup.bridge.commands import connection_store
from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from dbcheckup.server.errorlog import read_error_log
from dbcheckup.server.users import UserSnapshots, read_users
from dbcheckup.storage import get_database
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


def _store(db: SampleDatabase) -> UserSnapshots:
    record = connection_store().create(
        {
            "name": "live",
            "engine": db.engine,
            "host": db.host,
            "port": db.port,
            "username": db.user,
            "database": db.database,
        }
    )
    return UserSnapshots(get_database(), record["id"])


def test_postgres_users_list_connection_user_is_active(pg_db: SampleDatabase) -> None:
    """O usuário que está conectado aparece ativo, com ou sem pg_stat_statements."""
    session = _session(pg_db)
    try:
        result = read_users(session, _store(pg_db))
    finally:
        session.close()
    users = {u["user"]: u for u in result["users"]}
    assert users[pg_db.user]["state"] == "active"
    assert users[pg_db.user]["connected_now"] >= 1
    assert result["engine"] == "postgresql"
    assert result["source"] in ("pg_stat_statements", "history")
    if result["source"] == "history":
        assert "no_counters" in result["warnings"]
        assert result["howto"]


def test_mysql_users_list_has_counters_and_registered_accounts(mysql_db: SampleDatabase) -> None:
    """Contadores do performance_schema e contas cadastradas."""
    session = _session(mysql_db)
    try:
        store = _store(mysql_db)
        result = read_users(session, store)
        again = read_users(session, store)
    finally:
        session.close()
    users = {u["user"]: u for u in result["users"]}
    assert result["source"] == "performance_schema"
    assert users[mysql_db.user]["state"] == "active"
    assert (users[mysql_db.user]["interactions"] or 0) > 0
    assert result["counted_since"] is not None
    assert all(u["registered"] for u in users.values() if u["account_hosts"])
    assert again["snapshots"] == 1  # a segunda leitura veio antes de uma hora


def test_mysql_error_log_reads_or_explains(mysql_db: SampleDatabase) -> None:
    """Lê a tabela do log quando existe (8.0.22+) e nunca falha."""
    session = _session(mysql_db)
    try:
        by_user = read_error_log(session, user=mysql_db.user)
        everything = read_error_log(session)
    finally:
        session.close()
    for result in (by_user, everything):
        assert result["engine"] == "mysql"
        if result["available"]:
            assert result["source"] == "performance_schema.error_log"
            assert all(e["kind"] == "aborted_connection" for e in result["entries"])
        else:
            assert result["reason"] in ("permission_denied", "not_available")


def test_postgres_error_log_uses_access_log(pg_db: SampleDatabase) -> None:
    session = _session(pg_db)
    try:
        result = read_error_log(session)
    finally:
        session.close()
    assert result["engine"] == "postgresql"
    assert result["available"] or result["reason"]
