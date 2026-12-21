"""consulta longa inteira para copiar, contra o banco de exemplo.

Uma consulta de ~20 mil caracteres roda em outra sessão. No MySQL o performance_schema guarda só
1024 bytes dela, mas o app completa a consulta em execução; no PostgreSQL o limite é do servidor
(`track_activity_query_size`, 1 kB no ambiente de teste) e a sessão sai marcada como cortada.
"""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Iterator

from dbcheckup.clients import ClientSession, read_clients
from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from testenv import scenarios
from testenv.settings import SampleDatabase

COLUMNS = ", ".join(f"{i} AS c{i}" for i in range(1500))


def _reader(db: SampleDatabase) -> Session:
    return open_session(
        ConnectionParams(
            engine="postgresql" if db.engine == "postgresql" else "mysql",
            host=db.host,
            port=db.port,
            username=db.user,
            password=db.password,
            database=db.database,
        )
    )


def _long_sql(db: SampleDatabase, seconds: int) -> str:
    sleep = f"pg_sleep({seconds})" if db.engine == "postgresql" else f"SLEEP({seconds})"
    return f"SELECT {sleep}, {COLUMNS}"


@contextlib.contextmanager
def _running(db: SampleDatabase, sql: str) -> Iterator[None]:
    other = scenarios.open_session(db, "long")

    def run() -> None:
        with contextlib.suppress(Exception):
            other.execute(sql)

    thread = threading.Thread(target=run)
    thread.start()
    try:
        yield
    finally:
        if db.engine == "postgresql":
            with contextlib.suppress(Exception):
                other.cancel()  # type: ignore[union-attr]
        else:
            killer = scenarios.open_session(db, "killer")
            with contextlib.suppress(Exception):
                killer.execute(f"KILL QUERY {other.thread_id}")  # type: ignore[union-attr]
            killer.close()
        thread.join(timeout=10)
        with contextlib.suppress(Exception):
            other.close()


def _find(reader: Session, state: str) -> ClientSession | None:
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        for s in read_clients(reader)["sessions"]:
            if s["application"] == "dbcheckup-scenario-long" and s["state"] == state:
                return s
        time.sleep(0.3)
    return None


def test_long_running_query_text(any_db: SampleDatabase) -> None:
    """MySQL: inteira; PostgreSQL: cortada pelo servidor e marcada."""
    sql = _long_sql(any_db, 20)
    reader = _reader(any_db)
    try:
        with _running(any_db, sql):
            found = _find(reader, "active")
            limit = read_clients(reader)["query_limit"]
    finally:
        reader.close()
    assert found is not None
    if any_db.engine == "mysql":
        assert found["query"] == sql
        assert found["query_cut"] is None
        assert limit is not None
        assert limit["name"] == "performance_schema_max_sql_text_length"
    else:
        assert limit is not None
        assert limit["name"] == "track_activity_query_size"
        assert found["query_cut"] == "server"
        assert sql.startswith(found["query"])
        assert len(found["query"].encode()) < limit["bytes"]


def test_mysql_idle_last_query_is_marked_cut(mysql_db: SampleDatabase) -> None:
    """a última consulta de uma sessão parada fica cortada pelo servidor, marcada."""
    sql = _long_sql(mysql_db, 0)
    reader = _reader(mysql_db)
    other = scenarios.open_session(mysql_db, "long")
    try:
        other.execute(sql)
        found = _find(reader, "idle")
    finally:
        other.close()
        reader.close()
    assert found is not None
    assert found["query_cut"] == "server"
    # o MySQL põe "..." no fim do texto que cortou
    assert found["query"].endswith("...")
    assert sql.startswith(found["query"].removesuffix("..."))
