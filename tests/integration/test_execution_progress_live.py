"""Andamento durante Executar e intervenções no PostgreSQL 17 e no MySQL 8."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from dbcheckup.diagnostics import dbprogress
from testenv.settings import SampleDatabase

TABLE = "teste_progresso"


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
def big_table(any_db: SampleDatabase) -> Iterator[str]:
    session = _admin(any_db)
    try:
        if any_db.engine == "postgresql":
            session.fetch_all(f"DROP TABLE IF EXISTS public.{TABLE}")
            session.fetch_all(
                f"CREATE TABLE public.{TABLE} AS "
                "SELECT g AS id, md5(g::text) AS c FROM generate_series(1, 1500000) g"
            )
            yield f"CREATE INDEX {TABLE}_c ON public.{TABLE} (c)"
            session.fetch_all(f"DROP TABLE IF EXISTS public.{TABLE}")
        else:
            session.fetch_all(f"DROP TABLE IF EXISTS {TABLE}")
            session.fetch_all(
                f"CREATE TABLE {TABLE} (id INT PRIMARY KEY AUTO_INCREMENT, c CHAR(32))"
            )
            session.fetch_all(
                # MD5() não existe no MySQL 9.7 e 26.10; SHA2 existe em todas as versões
                f"INSERT INTO {TABLE} (c) SELECT LEFT(SHA2(RAND(), 256), 32) "
                "FROM information_schema.columns a, "
                "information_schema.columns b LIMIT 500000"
            )
            yield f"ALTER TABLE {TABLE} ADD INDEX ix_progresso (c)"
            session.fetch_all(f"DROP TABLE IF EXISTS {TABLE}")
    finally:
        session.close()


def test_findings_run_exposes_command_and_database_progress(
    any_db: SampleDatabase, big_table: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Comando atual e, quando o banco informa, o andamento real."""
    if any_db.engine == "mysql":
        # sem o consumidor de estágios o MySQL não informa andamento (o app não o liga sozinho)
        root = open_session(
            ConnectionParams(
                engine="mysql",
                host=any_db.host,
                port=any_db.port,
                username="root",
                password="dbcheckup",
                database=any_db.database,
                read_only=False,
            )
        )
        root.fetch_all(
            "UPDATE performance_schema.setup_consumers SET ENABLED = 'YES' "
            "WHERE NAME = 'events_stages_current'"
        )
        root.close()
    monkeypatch.setattr(dbprogress, "POLL_SECONDS", 0.05)
    api = BridgeApi()
    form = {
        "name": "Teste",
        "engine": any_db.engine,
        "host": any_db.host,
        "port": any_db.port,
        "username": any_db.user,
        "database": any_db.database,
    }
    cid = int(
        api.call("connections.create", {"connection": form, "password": any_db.password})["result"][
            "id"
        ]
    )
    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    outcome: dict[str, Any] = {}

    def run() -> None:
        outcome.update(
            api.call(
                "findings.run",
                {"id": cid, "statements": [big_table], "confirmed": True, "run_id": "run-prog"},
            )
        )

    thread = threading.Thread(target=run)
    thread.start()
    seen_command: str | None = None
    seen_db: dict[str, Any] | None = None
    while thread.is_alive():
        info = api.call("progress.get", {"run_id": "run-prog"})["result"]
        if info:
            seen_command = info["command"] or seen_command
            if info["db"] and info["db"].get("total"):
                seen_db = info["db"]
        time.sleep(0.03)
    thread.join()
    assert outcome["ok"] is True, outcome
    assert seen_command == big_table
    assert seen_db is not None
    assert seen_db["percent"] is not None
    assert seen_db["source"] in ("pg_stat_progress_create_index", "events_stages_current")
