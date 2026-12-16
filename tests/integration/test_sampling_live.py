"""Amostragem de clientes contra o banco de exemplo: uma rodada grava a sessão parada do
cenário `idle`, e a linha do tempo do cliente a mostra."""

from __future__ import annotations

import datetime as dt
import time

from dbcheckup.dbaccess import ConnectionParams, open_session
from dbcheckup.sampling import ClientKey, Sampler, SampleStore
from dbcheckup.storage import get_database
from testenv import scenarios
from testenv.settings import SampleDatabase


def test_one_round_records_the_idle_client(any_db: SampleDatabase) -> None:
    db = get_database()
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO connections (id, name, engine, host, port, username) "
            "VALUES (1, 'c', ?, ?, ?, ?)",
            (any_db.engine, any_db.host, any_db.port, any_db.user),
        )
    params = ConnectionParams(
        engine="postgresql" if any_db.engine == "postgresql" else "mysql",
        host=any_db.host,
        port=any_db.port,
        username=any_db.user,
        password=any_db.password,
        database=any_db.database,
    )
    store = SampleStore(db)
    sampler = Sampler(
        1,
        lambda: open_session(params),
        store,
        lambda: {"interval_seconds": 30, "retention_days": 7},
    )
    with scenarios.idle_in_transaction(any_db, 30):
        time.sleep(0.5)
        sampler.sample_once()
    sampler.stop()
    assert sampler.last_error is None
    rows = db.query("SELECT * FROM client_samples WHERE application = 'dbcheckup-scenario-idle'")
    assert len(rows) == 1
    assert rows[0]["state"] == "idle_in_transaction"
    assert "UPDATE products" in rows[0]["query"]
    now = dt.datetime.now(dt.UTC)
    history = store.history(
        1,
        ClientKey(any_db.user, "dbcheckup-scenario-idle", rows[0]["client_host"]),
        since=now - dt.timedelta(hours=1),
        until=now + dt.timedelta(seconds=1),
    )
    assert [b["state"] for b in history["buckets"]] == ["idle_in_transaction"]
