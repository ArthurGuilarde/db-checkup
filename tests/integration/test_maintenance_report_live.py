"""O resultado de ANALYZE, VACUUM e OPTIMIZE traz o estado da tabela antes e depois."""

from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from dbcheckup.interventions.maintenance import MAINTENANCE
from testenv.settings import SampleDatabase

TABLE = "teste_manutencao"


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


@pytest.fixture
def table(any_db: SampleDatabase) -> Iterator[str]:
    """Tabela própria do teste, com linhas apagadas (lixo para o VACUUM e o OPTIMIZE)."""
    session = _admin(any_db)
    try:
        if any_db.engine == "postgresql":
            session.fetch_all(f"DROP TABLE IF EXISTS public.{TABLE}")
            session.fetch_all(f"CREATE TABLE public.{TABLE} (id int PRIMARY KEY, note text)")
            session.fetch_all(
                f"INSERT INTO public.{TABLE} "
                "SELECT g, repeat('x', 200) FROM generate_series(1, 5000) g"
            )
            session.fetch_all(f"DELETE FROM public.{TABLE} WHERE id % 2 = 0")
        else:
            session.fetch_all(f"DROP TABLE IF EXISTS {TABLE}")
            session.fetch_all(f"CREATE TABLE {TABLE} (id int PRIMARY KEY, note varchar(250))")
            for start in range(0, 5000, 1000):
                values = ",".join(f"({i}, REPEAT('x', 200))" for i in range(start, start + 1000))
                session.fetch_all(f"INSERT INTO {TABLE} VALUES {values}")
            session.fetch_all(f"DELETE FROM {TABLE} WHERE id % 2 = 0")
        session.fetch_all("COMMIT")
    finally:
        session.close()
    yield TABLE
    session = _admin(any_db)
    try:
        prefix = "public." if any_db.engine == "postgresql" else ""
        session.fetch_all(f"DROP TABLE IF EXISTS {prefix}{TABLE}")
    finally:
        session.close()


def _run(api: BridgeApi, cid: int, intervention: str, schema: str, name: str) -> dict[str, Any]:
    res = api.call(
        "interventions.run",
        {
            "id": cid,
            "intervention": intervention,
            "params": {"schema": schema, "table": name},
            "confirmed": True,
        },
    )
    assert res["ok"] is True, res
    report = res["result"]["maintenance"]
    assert report is not None
    return report  # type: ignore[no-any-return]


def _connect(api: BridgeApi, db: SampleDatabase) -> int:
    form = {
        "name": "manutencao",
        "engine": db.engine,
        "host": db.host,
        "port": db.port,
        "username": db.user,
        "database": db.database,
    }
    cid = int(
        api.call("connections.create", {"connection": form, "password": db.password})["result"][
            "id"
        ]
    )
    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    assert api.call("connections.open", {"id": cid})["ok"] is True
    return cid


def _fields(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {c["field"]: c for c in report["changes"]}


def test_analyze_reports_what_changed(any_db: SampleDatabase, table: str) -> None:
    api = BridgeApi()
    cid = _connect(api, any_db)
    try:
        schema = "public" if any_db.engine == "postgresql" else any_db.database
        intervention = f"{any_db.engine}.tables.analyze"
        deadline = time.monotonic() + 8
        report = _run(api, cid, intervention, schema, table)
        assert report["kind"] == "analyze"
        assert report["available"] is True
        fields = _fields(report)
        if any_db.engine == "postgresql":
            assert fields["last_analyze"]["before"] is None
            assert fields["last_analyze"]["after"] is not None
            assert fields["last_analyze"]["changed"] is True
            assert fields["n_live_tup"]["after"] == 2500
            assert report["changed"] >= 2
        else:
            assert fields["stats_n_rows"]["after"] is not None
            assert fields["stats_last_update"]["after"] is not None
        assert time.monotonic() < deadline + 60
    finally:
        api.call("connections.close", {"id": cid})


def test_maintenance_of_the_engine_cleans_up(any_db: SampleDatabase, table: str) -> None:
    api = BridgeApi()
    cid = _connect(api, any_db)
    try:
        if any_db.engine == "postgresql":
            report = _run(api, cid, "postgresql.tables.vacuum", "public", table)
            assert report["kind"] == "vacuum"
            fields = _fields(report)
            assert fields["last_vacuum"]["after"] is not None
            assert fields["n_dead_tup"]["after"] == 0
        else:
            report = _run(api, cid, "mysql.tables.optimize", any_db.database, table)
            assert report["kind"] == "optimize"
            fields = _fields(report)
            # as estatísticas do InnoDB são estimativas (o "antes" pode estar defasado): o que
            # vale é a tabela recriada trazer tamanho e espaço livre lidos de novo
            assert fields["size_bytes"]["after"] > 0
            assert fields["data_free"]["after"] is not None
    finally:
        api.call("connections.close", {"id": cid})


def test_only_table_maintenance_has_a_report() -> None:
    assert set(MAINTENANCE) == {
        "postgresql.tables.analyze",
        "postgresql.tables.vacuum",
        "mysql.tables.analyze",
        "mysql.tables.optimize",
    }
