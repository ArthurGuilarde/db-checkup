"""Conectar e detectar versão contra o ambiente de teste."""

import dataclasses

import pytest

from dbcheckup.bridge import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, DbAccessError, ErrorKind, open_session, probe
from testenv.settings import SampleDatabase


def _params(db: SampleDatabase, **change: object) -> ConnectionParams:
    params = ConnectionParams(
        engine="postgresql" if db.engine == "postgresql" else "mysql",
        host=db.host,
        port=db.port,
        username=db.user,
        password=db.password,
        database=db.database,
    )
    return dataclasses.replace(params, **change)  # type: ignore[arg-type]


PG_SUPPORTED = (15, 16, 17, 18, 19)
MYSQL_SUPPORTED_MAJORS = (8, 9, 26)  # 8.0, 8.4, 9.7 e 26.10 (numeração por calendário)


def test_detects_postgres_supported_major(pg_db: SampleDatabase) -> None:
    """A versão real do servidor é detectada (PostgreSQL 15 a 19)."""
    version = probe(_params(pg_db))
    assert version.product == "postgresql"
    assert version.major in PG_SUPPORTED
    assert version.display.startswith(f"PostgreSQL {version.major}.")
    assert f"PostgreSQL {version.major}" in version.raw


def test_detects_mysql_supported_major(mysql_db: SampleDatabase) -> None:
    """A versão real do MySQL é detectada, inclusive a numeração 9.x e 26.x."""
    version = probe(_params(mysql_db))
    assert version.product == "mysql"
    assert version.major in MYSQL_SUPPORTED_MAJORS
    assert version.display.startswith(f"MySQL {version.major}.")


def test_without_database_uses_the_default(any_db: SampleDatabase) -> None:
    assert probe(_params(any_db, database="")).major in (*MYSQL_SUPPORTED_MAJORS, *PG_SUPPORTED)


@pytest.mark.parametrize(
    ("change", "kind"),
    [
        ({"password": "errada"}, ErrorKind.AUTH_FAILED),
        ({"username": "ninguem"}, ErrorKind.AUTH_FAILED),
        ({"database": "nao_existe"}, ErrorKind.DATABASE_NOT_FOUND),
        ({"port": 1}, ErrorKind.HOST_UNREACHABLE),
        ({"host": "host-que-nao-existe.invalid"}, ErrorKind.HOST_UNREACHABLE),
    ],
)
def test_errors_are_explained(any_db: SampleDatabase, change: dict[str, object], kind: str) -> None:
    with pytest.raises(DbAccessError) as info:
        probe(_params(any_db, **change))
    assert info.value.kind == kind
    assert info.value.detail


def test_queries_have_a_time_limit(any_db: SampleDatabase) -> None:
    sql = "SELECT pg_sleep(3)" if any_db.engine == "postgresql" else "SELECT SLEEP(3)"
    session = open_session(_params(any_db, statement_timeout_ms=1000))
    try:
        if any_db.engine == "postgresql":
            with pytest.raises(DbAccessError) as info:
                session.fetch_all(sql)
            assert info.value.kind == ErrorKind.TIMEOUT
        else:
            # no MySQL, MAX_EXECUTION_TIME interrompe o SLEEP e ele devolve 1
            assert session.fetch_all(sql) == [(1,)]
    finally:
        session.close()


def test_bridge_open_against_real_server(any_db: SampleDatabase) -> None:
    api = BridgeApi()
    form = {
        "name": f"teste {any_db.engine}",
        "engine": any_db.engine,
        "host": any_db.host,
        "port": any_db.port,
        "username": any_db.user,
        "database": any_db.database,
    }
    tested = api.call("connections.test", {"connection": form, "password": any_db.password})
    assert tested["ok"] is True, tested
    cid = api.call("connections.create", {"connection": form, "password": any_db.password})[
        "result"
    ]["id"]
    opened = api.call("connections.open", {"id": cid})
    assert opened["ok"] is True, opened
    assert (
        opened["result"]["connection"]["server_version"] == tested["result"]["version"]["version"]
    )
    assert opened["result"]["rules"]["status"] == "exact"
