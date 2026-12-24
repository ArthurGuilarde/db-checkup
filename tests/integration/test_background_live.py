"""Comando em segundo plano no MySQL do ambiente de teste: ALTER TABLE preso no metadata lock."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ConnectionParams, DbAccessError, Session, open_session
from dbcheckup.live import background
from testenv.settings import SampleDatabase

DATABASE = "segundo_plano"
ALTER = "ALTER TABLE products ADD COLUMN extra int"
COLUMNS = (
    "SELECT COUNT(*) FROM information_schema.columns "
    "WHERE table_schema = 'segundo_plano' AND table_name = 'products' AND column_name = 'extra'"
)


def _session(db: SampleDatabase, database: str = DATABASE) -> Session:
    return open_session(
        ConnectionParams(
            engine="mysql",
            host=db.host,
            port=db.port,
            username=db.user,
            password=db.password,
            database=database,
            read_only=False,
        )
    )


@pytest.fixture
def schema(mysql_db: SampleDatabase) -> Iterator[None]:
    admin = _session(mysql_db, mysql_db.database)
    try:
        try:
            admin.fetch_all(f"CREATE DATABASE IF NOT EXISTS {DATABASE}")
        except DbAccessError as exc:
            pytest.skip(f"sem permissão para criar o banco {DATABASE}: {exc.detail}")
        admin.fetch_all(f"DROP TABLE IF EXISTS {DATABASE}.products")
        admin.fetch_all(f"CREATE TABLE {DATABASE}.products (id int PRIMARY KEY)")
        admin.fetch_all(f"INSERT INTO {DATABASE}.products VALUES (1), (2)")
        yield
    finally:
        admin.fetch_all(f"DROP DATABASE IF EXISTS {DATABASE}")
        admin.close()


def _call(api: BridgeApi, command: str, params: dict[str, Any]) -> Any:
    res = api.call(command, params)
    assert res["ok"], res
    return res["result"]


def _connect(api: BridgeApi, db: SampleDatabase) -> int:
    form = {
        "name": "segundo-plano",
        "engine": "mysql",
        "host": db.host,
        "port": db.port,
        "username": db.user,
        "database": DATABASE,
    }
    created = _call(api, "connections.create", {"connection": form, "password": db.password})
    cid = int(created["id"])
    _call(api, "connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    _call(api, "connections.open", {"id": cid})
    return cid


def _finished(api: BridgeApi, job_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 30
    while True:
        job = dict(_call(api, "editor.background_get", {"job_id": job_id}))
        if job["state"] != "running":
            return job
        assert time.monotonic() < deadline, job
        time.sleep(0.2)


def test_alter_waiting_for_the_metadata_lock_goes_to_background(
    mysql_db: SampleDatabase, schema: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """avisa, o editor segue usável, Parar e o resultado real no fim."""
    monkeypatch.setattr("dbcheckup.bridge.commands.editor_timeout_ms", lambda id: 1000)
    background.background_runs().clear()
    api = BridgeApi()
    cid = _connect(api, mysql_db)
    holder = _session(mysql_db)
    run_args = {"id": cid, "statements": [ALTER, "DELETE FROM products"], "confirmed": True}
    try:
        holder.fetch_all("BEGIN")
        holder.fetch_all("SELECT COUNT(*) FROM products")

        # Parar: o ALTER preso termina como parado e nada muda
        started = time.monotonic()
        run = _call(api, "editor.run", run_args)
        notice = run["background"]
        assert 1.0 <= time.monotonic() - started < 4
        assert (notice["sql"], notice["skipped"], run["results"]) == (ALTER, 1, [])
        other = _call(api, "editor.run", {"id": cid, "statements": ["SELECT 1 AS um"]})
        assert other["results"][0]["rows"] == [[1]]
        # passa do limite antigo do cliente (limite + 5 s) sem erro
        time.sleep(7)
        job = _call(api, "editor.background_get", {"job_id": notice["job_id"]})
        assert job["state"] == "running"
        assert _call(api, "editor.background_cancel", {"job_id": notice["job_id"]})["sent"] == 1
        job = _finished(api, notice["job_id"])
        assert job["state"] == "stopped", job
        assert holder.fetch_all(COLUMNS)[0][0] == 0

        # sem Parar: ao soltar o lock, termina com o resultado do banco
        notice = _call(api, "editor.run", run_args)["background"]
        time.sleep(1)
        holder.fetch_all("COMMIT")
        job = _finished(api, notice["job_id"])
        assert job["state"] == "done", job
        assert job["duration_ms"] >= 2000
        assert holder.fetch_all(COLUMNS)[0][0] == 1
        # o DELETE do lote não rodou
        assert holder.fetch_all("SELECT COUNT(*) FROM products")[0][0] == 2

        entries = _call(api, "actions.list", {"kind": "editor_write"})["entries"]
        assert [(e["sql"], e["status"]) for e in entries] == [(ALTER, "ok"), (ALTER, "error")]
        assert entries[0]["duration_ms"] >= 2000
    finally:
        holder.close()


def test_finding_write_waits_past_the_old_client_timeout_and_can_be_stopped(
    mysql_db: SampleDatabase, schema: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """com o limite de 1 s o Executar espera; commands.cancel para no servidor."""
    monkeypatch.setattr("dbcheckup.bridge.commands.EDITOR_TIMEOUT_MS", 1000)
    api = BridgeApi()
    cid = _connect(api, mysql_db)
    holder = _session(mysql_db)
    answer: dict[str, Any] = {}

    def run() -> None:
        args = {"id": cid, "statements": [ALTER], "confirmed": True, "run_id": "segundo-plano-live"}
        answer.update(api.call("findings.run", args))

    try:
        holder.fetch_all("BEGIN")
        holder.fetch_all("SELECT COUNT(*) FROM products")
        thread = threading.Thread(target=run)
        thread.start()
        thread.join(8)
        assert thread.is_alive(), answer
        assert _call(api, "commands.cancel", {"run_id": "segundo-plano-live"})["sent"] == 1
        thread.join(10)
        assert answer["result"]["results"][0]["error"]["code"] == "cancelled", answer
    finally:
        holder.close()
