"""Histórico de clientes por amostragem: preferências, gravação, limpeza, linha do tempo,
a thread de amostragem e os comandos da ponte."""

from __future__ import annotations

import datetime as dt
import time
from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.clients import ClientSession
from dbcheckup.dbaccess import (
    DbAccessError,
    ErrorKind,
    QueryResult,
    ServerVersion,
    parse_postgres_version,
)
from dbcheckup.sampling import (
    ClientKey,
    Sampler,
    SampleStore,
    SamplingSettings,
    client_host,
    get_settings,
    sampler_manager,
    set_settings,
)
from dbcheckup.settings import SettingsStore
from dbcheckup.storage import get_database

T0 = dt.datetime(2026, 12, 15, 10, 0, 0, tzinfo=dt.UTC)
KEY = ClientKey("app", "billing", "10.0.0.5")


def session(**change: Any) -> ClientSession:
    base: ClientSession = {
        "pid": 10,
        "user": "app",
        "application": "billing",
        "client": "10.0.0.5:51000",
        "database": "shop",
        "state": "active",
        "state_raw": "Query",
        "query": "SELECT 1",
        "query_seconds": 3,
        "state_seconds": 3,
        "xact_seconds": None,
        "connected_seconds": None,
        "wait": "",
        "own": False,
    }
    base.update(change)  # type: ignore[typeddict-item]
    return base


@pytest.fixture
def store() -> SampleStore:
    db = get_database()
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO connections (id, name, engine, host, port, username) "
            "VALUES (1, 'c', 'mysql', 'h', 3306, 'u')"
        )
    return SampleStore(db)


# --- preferências ----------------------------------------------------------------------------


def test_settings_default_to_arthur_decision_and_are_configurable() -> None:
    prefs = SettingsStore()
    assert get_settings(prefs) == {"interval_seconds": 30, "retention_days": 7}
    assert set_settings(prefs, interval_seconds=60) == {"interval_seconds": 60, "retention_days": 7}
    assert set_settings(prefs, retention_days=30)["retention_days"] == 30
    for bad in ({"interval_seconds": 1}, {"retention_days": 0}, {"retention_days": True}):
        with pytest.raises(ValueError, match="precisa ser inteiro"):
            set_settings(prefs, **bad)


def test_bad_saved_preference_falls_back_to_default() -> None:
    prefs = SettingsStore()
    prefs.set("sampling.interval_seconds", "rápido")
    prefs.set("sampling.retention_days", 1000)
    assert get_settings(prefs) == {"interval_seconds": 30, "retention_days": 90}


@pytest.mark.parametrize(
    ("raw", "host"),
    [("10.0.0.5:51000", "10.0.0.5"), ("localhost", "localhost"), ("::1", "::1"), ("", "")],
)
def test_client_host_drops_the_port(raw: str, host: str) -> None:
    assert client_host(raw) == host


# --- gravação, limpeza e linha do tempo ------------------------------------------------------


def test_record_keeps_query_only_when_it_matters(store: SampleStore) -> None:
    store.record(
        1,
        T0,
        [
            session(),
            session(pid=11, state="idle", query="SELECT antigo", state_seconds=40),
            session(pid=12, state="idle_in_transaction", query="UPDATE x" * 200, state_seconds=9),
        ],
    )
    rows = {r["pid"]: r for r in store.db.query("SELECT * FROM client_samples")}
    assert rows[10]["client_host"] == "10.0.0.5"
    assert rows[10]["seconds"] == 3
    assert rows[11]["query"] == ""
    assert rows[11]["seconds"] == 40
    assert len(rows[12]["query"]) == 500


def test_purge_deletes_only_samples_older_than_retention(store: SampleStore) -> None:
    store.record(1, T0 - dt.timedelta(days=8), [session()])
    store.record(1, T0 - dt.timedelta(days=6), [session()])
    assert store.purge(T0, 7) == 1
    assert store.count(1) == 1


def test_deleting_the_connection_deletes_its_samples(store: SampleStore) -> None:
    store.record(1, T0, [session()])
    with store.db.transaction() as conn:
        conn.execute("DELETE FROM connections WHERE id = 1")
    assert store.count() == 0


def test_history_is_a_simple_timeline_of_one_client(store: SampleStore) -> None:
    store.record(1, T0, [session(), session(pid=11, state="idle", state_seconds=5)])
    store.record(
        1,
        T0 + dt.timedelta(seconds=30),
        [session(query_seconds=33), session(pid=11, state="idle_in_transaction", query="UPDATE")],
    )
    store.record(1, T0 + dt.timedelta(seconds=30), [session(pid=99, user="outro")])
    history = store.history(1, KEY, since=T0, until=T0 + dt.timedelta(minutes=2))
    assert history["bucket_seconds"] == 1  # 2 min / 240 pontos
    assert [b["start"] for b in history["buckets"]] == [
        "2026-12-15T10:00:00+00:00",
        "2026-12-15T10:00:30+00:00",
    ]
    first, second = history["buckets"]
    assert (first["sessions"], first["active"], first["idle"], first["state"]) == (
        2,
        1,
        1,
        "active",
    )
    assert second["state"] == "idle_in_transaction"
    assert second["max_seconds"] == 33
    assert second["query"] == "SELECT 1"
    assert second["pids"] == [10, 11]  # o cliente "outro" não entra


def test_history_groups_many_samples_into_few_points(store: SampleStore) -> None:
    for i in range(0, 24 * 120):  # 24 h a cada 30 s
        store.record(1, T0 + dt.timedelta(seconds=30 * i), [session(query_seconds=i)])
    history = store.history(1, KEY, since=T0, until=T0 + dt.timedelta(hours=24))
    assert len(history["buckets"]) == 240
    assert history["bucket_seconds"] == 360
    assert history["buckets"][0]["samples"] == 12
    assert history["buckets"][0]["max_seconds"] == 11


# --- thread de amostragem -------------------------------------------------------------------


class FakeSession:
    def __init__(self, rows: list[tuple[Any, ...]] | Exception) -> None:
        self.rows = rows
        self.closed = False

    @property
    def server_version(self) -> ServerVersion:
        return parse_postgres_version(170012)

    @property
    def read_only(self) -> bool:
        return True

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        if isinstance(self.rows, Exception):
            raise self.rows
        return self.rows

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
        return QueryResult([], self.fetch_all(sql))

    def close(self) -> None:
        self.closed = True


PG_ROW = (7, "app", "billing", "10.0.0.5", "shop", "active", "SELECT 1", 3, 3, None, 60, "")
FAST: SamplingSettings = {"interval_seconds": 0, "retention_days": 7}


def test_sample_once_records_and_reopens_after_errors(store: SampleStore) -> None:
    opened: list[FakeSession] = []

    def opener() -> FakeSession:
        opened.append(FakeSession([PG_ROW]))
        return opened[-1]

    sampler = Sampler(1, opener, store, lambda: FAST, now=lambda: T0)
    sampler.sample_once()
    assert (sampler.samples, sampler.last_error, store.count(1)) == (1, None, 1)
    # a mesma sessão serve à próxima rodada; erro fecha e guarda o código
    opened[0].rows = DbAccessError(ErrorKind.HOST_UNREACHABLE, "caiu")
    sampler.sample_once()
    assert sampler.last_error == "host_unreachable"
    assert opened[0].closed
    sampler.sample_once()
    assert len(opened) == 2
    assert (sampler.samples, sampler.status()["last_error"]) == (2, None)


@pytest.mark.real_sampler
def test_thread_samples_until_stopped_and_closes_the_session(store: SampleStore) -> None:
    opened: list[FakeSession] = []

    def opener() -> FakeSession:
        opened.append(FakeSession([PG_ROW]))
        return opened[-1]

    sampler = Sampler(1, opener, store, lambda: FAST)
    manager = sampler_manager()
    manager.start(sampler)
    deadline = time.monotonic() + 5
    while sampler.samples < 3 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert sampler.running
    assert manager.stop(1) is True
    assert not sampler.running
    assert opened[0].closed
    assert store.count(1) >= 3
    assert manager.stop(1) is False


# --- ponte -----------------------------------------------------------------------------------

FORM = {
    "name": "PG",
    "engine": "postgresql",
    "host": "localhost",
    "port": 5432,
    "username": "u",
    "database": "shop",
}


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> BridgeApi:
    monkeypatch.setattr(
        "dbcheckup.bridge.commands.probe", lambda params: parse_postgres_version(170012)
    )
    return BridgeApi()


def test_open_starts_sampling_and_close_stops_it(api: BridgeApi) -> None:
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    assert api.call("sampling.status", {"id": cid})["result"]["running"] is False
    assert api.call("connections.open", {"id": cid})["ok"] is True
    sampler = sampler_manager().get(cid)
    assert sampler is not None
    # thread desligada nos testes (conftest: STUB_START)
    assert sampler.started_at == dt.datetime(2000, 1, 1, tzinfo=dt.UTC)
    closed = api.call("connections.close", {"id": cid})["result"]
    assert closed == {"id": cid, "sampling_stopped": True, "was_live": True}
    assert sampler_manager().get(cid) is None


def test_editing_or_deleting_the_connection_stops_sampling(api: BridgeApi) -> None:
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    api.call("connections.open", {"id": cid})
    api.call("connections.update", {"id": cid, "connection": {**FORM, "port": 5433}})
    assert sampler_manager().get(cid) is None
    api.call("connections.open", {"id": cid})
    api.call("connections.delete", {"id": cid})
    assert sampler_manager().running_ids() == []


def test_settings_commands(api: BridgeApi) -> None:
    res = api.call("sampling.settings")["result"]
    assert res == {
        "interval_seconds": 30,
        "retention_days": 7,
        "interval_range": [5, 3600],
        "retention_range": [1, 90],
    }
    res = api.call("sampling.set_settings", {"interval_seconds": 10, "retention_days": 1})
    assert (res["result"]["interval_seconds"], res["result"]["retention_days"]) == (10, 1)
    bad = api.call("sampling.set_settings", {"interval_seconds": 2})
    assert bad["error"]["code"] == "invalid_params"


def test_history_command(api: BridgeApi) -> None:
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    now = dt.datetime.now(dt.UTC)
    SampleStore(get_database()).record(cid, now - dt.timedelta(minutes=5), [session()])
    params = {"id": cid, "user": "app", "application": "billing", "client": "10.0.0.5:4000"}
    res = api.call("clients.history", params)
    assert res["ok"] is True, res
    assert res["result"]["client_host"] == "10.0.0.5"
    assert len(res["result"]["buckets"]) == 1
    assert api.call("clients.history", {**params, "hours": 3})["error"]["code"] == "invalid_params"
    missing = api.call("clients.history", {**params, "id": 999})
    assert missing["error"]["code"] == "connection_not_found"
