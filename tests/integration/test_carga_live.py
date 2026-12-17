"""Cenários de carga do testenv: cada efeito aparece no banco e `limpar` desfaz."""

from __future__ import annotations

import argparse
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest

from testenv import carga
from testenv.settings import SampleDatabase

ARGS = argparse.Namespace(formato="csvlog")


@pytest.fixture
def db(any_db: SampleDatabase) -> Iterator[SampleDatabase]:
    carga.limpar(any_db, ARGS)
    yield any_db
    carga.limpar(any_db, ARGS)


def _rows(db: SampleDatabase, sql: str) -> list[tuple[Any, ...]]:
    conn = carga.Conn(db, admin=True)
    try:
        return conn.rows(sql)
    finally:
        conn.close()


def test_fragmentacao_deixa_espaco_livre_ou_linhas_mortas(db: SampleDatabase) -> None:
    """A tabela fica com o que o OPTIMIZE ou o VACUUM limpariam."""
    carga.fragmentacao(db, ARGS)
    if db.engine == "postgresql":
        dead = _rows(
            db, "SELECT n_dead_tup FROM pg_stat_user_tables WHERE relname = 'carga_fragmentada'"
        )
        assert dead[0][0] > 100_000
    else:
        free = _rows(
            db,
            "SELECT data_free FROM information_schema.tables WHERE table_name = 'carga_fragmentada'",
        )
        assert free[0][0] > 0


def test_contas_e_limpar(db: SampleDatabase) -> None:
    """As quatro contas existem e o `limpar` as remove com as tabelas."""
    carga.contas(db, ARGS)
    if db.engine == "postgresql":
        sql = "SELECT count(*) FROM pg_roles WHERE rolname LIKE 'carga\\_%'"
    else:
        sql = "SELECT count(*) FROM mysql.user WHERE user LIKE 'carga\\_%'"
    assert _rows(db, sql)[0][0] == 4
    carga.limpar(db, ARGS)
    assert _rows(db, sql)[0][0] == 0


def test_cadeia_de_bloqueio_forma_a_b_c(db: SampleDatabase) -> None:
    """Duas sessões esperando em cadeia, e tudo desfeito ao sair."""
    with carga.cadeia_de_bloqueio(db, 20):
        time.sleep(2)
        if db.engine == "postgresql":
            sql = (
                "SELECT count(*) FROM pg_stat_activity WHERE application_name LIKE 'carga-cadeia-%' "
                "AND cardinality(pg_blocking_pids(pid)) > 0"
            )
        else:
            sql = "SELECT count(*) FROM sys.innodb_lock_waits"
        assert _rows(db, sql)[0][0] == 2
    sql_left = (
        "SELECT count(*) FROM pg_stat_activity WHERE application_name LIKE 'carga-cadeia-%'"
        if db.engine == "postgresql"
        else "SELECT count(*) FROM information_schema.innodb_trx"
    )
    for _ in range(20):  # o servidor leva um instante para soltar sessões fechadas
        if _rows(db, sql_left)[0][0] == 0:
            break
        time.sleep(0.25)
    assert _rows(db, sql_left)[0][0] == 0


def test_sessoes_paradas_e_muitas_conexoes(db: SampleDatabase) -> None:
    """As sessões ficam abertas durante o cenário e somem ao sair."""
    sql = (
        "SELECT count(*) FROM pg_stat_activity WHERE application_name LIKE 'carga-%' AND pid <> pg_backend_pid()"
        if db.engine == "postgresql"
        else "SELECT count(*) FROM information_schema.processlist WHERE info IS NULL OR info NOT LIKE '%processlist%'"
    )
    with carga.sessoes_paradas(db, 5):
        assert _rows(db, sql)[0][0] >= 20
    with carga.muitas_conexoes(db, 5):
        assert _rows(db, sql)[0][0] >= 60
    threading.Event().wait(0.5)
    assert _rows(db, sql)[0][0] < 5


def test_consultas_pesadas_gera_ranking_previsivel(db: SampleDatabase) -> None:
    """A lenta lidera por tempo, a frequente por execuções e o filtro acha a tabela."""
    from dbcheckup.dbaccess import ConnectionParams, open_session  # noqa: PLC0415
    from dbcheckup.queries import read_heavy_queries  # noqa: PLC0415

    carga.consultas_pesadas(db, ARGS)
    session = open_session(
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
    try:
        by_time = read_heavy_queries(
            session, sort="total_time", limit=200, table="carga_consulta_b"
        )
        by_calls = read_heavy_queries(session, sort="calls", limit=200, table="carga_consulta_a")
        only_a = read_heavy_queries(session, sort="total_time", limit=200, table="carga_consulta_a")
    finally:
        session.close()
    assert by_time["available"], by_time["reason"]
    assert by_time["queries"][0]["calls"] >= 4
    assert by_time["queries"][0]["total_ms"] >= 1800
    assert by_calls["queries"][0]["calls"] >= 500
    assert all("carga_consulta_b" not in q["sql"] for q in only_a["queries"])
