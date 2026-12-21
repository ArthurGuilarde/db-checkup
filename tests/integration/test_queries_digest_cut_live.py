"""consulta longa na aba Consultas do MySQL, contra o banco de exemplo (8.4 e 8.0).

O texto normalizado (DIGEST_TEXT) para no limite do digest, que conta bytes de tokens: o texto
fica abaixo do limite em bytes e sem marca de corte. O app marca a consulta como cortada e, se uma
sessão a executa no momento da leitura, traz o texto inteiro dela.
"""

from __future__ import annotations

import contextlib
import threading
import time
import uuid

import pytest

from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from dbcheckup.queries import read_heavy_queries
from testenv import scenarios, settings
from testenv.settings import SampleDatabase


@pytest.fixture(params=["8.4", "8.0"])
def my_db(request: pytest.FixtureRequest) -> SampleDatabase:
    db = settings.mysql() if request.param == "8.4" else settings.mysql80()
    if not db.is_up():
        pytest.skip(
            f"MySQL {request.param} fora do ar ({db.host}:{db.port}); suba com: "
            "docker compose -f testenv/compose.yaml --profile extra up -d --wait mysql mysql80"
        )
    return db


def _reader(db: SampleDatabase) -> Session:
    return open_session(
        ConnectionParams(
            engine="mysql",
            host=db.host,
            port=db.port,
            username=db.user,
            password=db.password,
            database=db.database,
            read_only=True,
        )
    )


def _long_sql(marker: str, seconds: int) -> str:
    # o formato que o Power BI gera: `$Table`.`coluna` AS `coluna`, muitas vezes
    columns = ", ".join(f"`$Table`.`id` AS `{marker}_Coluna_{i}`" for i in range(120))
    return f"SELECT SLEEP({seconds}) AS s, {columns} FROM orders AS `$Table` LIMIT 1"


def _find(db: SampleDatabase, marker: str) -> dict[str, object] | None:
    reader = _reader(db)
    try:
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            result = read_heavy_queries(reader, sort="calls", limit=200, schema="shop")
            for q in result["queries"]:
                if marker in q["sql"]:
                    return {"query": q, "limits": result.get("text_limits")}
            time.sleep(0.3)
    finally:
        reader.close()
    return None


def _run_once(db: SampleDatabase, marker: str) -> None:
    other = scenarios.open_session(db, "long")
    try:
        other.execute(_long_sql(marker, 0))
    finally:
        other.close()


def test_digest_cut_below_the_limit_is_marked(my_db: SampleDatabase) -> None:
    """o DIGEST_TEXT cortado fica abaixo do limite e o app marca mesmo assim."""
    marker = f"m{uuid.uuid4().hex[:8]}"
    _run_once(my_db, marker)
    found = _find(my_db, marker)
    assert found is not None
    q, limits = found["query"], found["limits"]
    assert isinstance(q, dict)
    assert isinstance(limits, dict)
    assert q["truncated"] is True
    assert q["sample_truncated"] is True
    assert q["full_sql"] is None  # ninguém executa a consulta agora
    assert len(q["sql"].encode()) < limits["digest"]  # o servidor cortou abaixo do limite


def test_running_query_brings_full_text(my_db: SampleDatabase) -> None:
    """com a consulta em execução, o texto inteiro vem da sessão."""
    marker = f"m{uuid.uuid4().hex[:8]}"
    # o resumo por digest só ganha a linha quando a consulta termina: roda uma vez antes
    _run_once(my_db, marker)
    sql = _long_sql(marker, 20)
    other = scenarios.open_session(my_db, "long")

    def run() -> None:
        with contextlib.suppress(Exception):
            other.execute(sql)

    thread = threading.Thread(target=run)
    thread.start()
    try:
        reader = _reader(my_db)
        try:
            full = None
            deadline = time.monotonic() + 10
            while full is None and time.monotonic() < deadline:
                result = read_heavy_queries(reader, sort="calls", limit=200)
                full = next(
                    (q for q in result["queries"] if marker in q["sql"] and q.get("full_sql")),
                    None,
                )
                time.sleep(0.3)
        finally:
            reader.close()
    finally:
        killer = scenarios.open_session(my_db, "killer")
        with contextlib.suppress(Exception):
            killer.execute(f"KILL QUERY {other.thread_id}")  # type: ignore[union-attr]
        killer.close()
        thread.join(timeout=10)
        with contextlib.suppress(Exception):
            other.close()
    assert full is not None
    assert full["truncated"] is True
    assert full["full_sql"] == sql
    assert full["full_sql_source"] == "running"
    assert {"schema": "", "name": "orders"} in full["tables"]
