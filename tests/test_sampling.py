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
        "trx_rows_modified": None,
        "trx_rows_locked": None,
        "trx_tables_locked": None,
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
    defaults = {"interval_seconds": 30, "retention_days": 7, "max_rows": 500_000}
    assert get_settings(prefs) == defaults
    assert set_settings(prefs, interval_seconds=60) == {**defaults, "interval_seconds": 60}
    assert set_settings(prefs, retention_days=30)["retention_days"] == 30
    for bad in ({"interval_seconds": 1}, {"retention_days": 0}, {"retention_days": True}):
        with pytest.raises(ValueError, match="precisa ser inteiro"):
            set_settings(prefs, **bad)


def test_bad_saved_preference_falls_back_to_default() -> None:
    prefs = SettingsStore()
    prefs.set("sampling.interval_seconds", "rápido")
    prefs.set("sampling.retention_days", 1000)
    assert get_settings(prefs) == {
        "interval_seconds": 30,
        "retention_days": 90,
        "max_rows": 500_000,
    }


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
    # Duração e comando são da sessão do pior estado (a 11, parada com transação)
    assert second["worst_pid"] == 11
    assert second["max_seconds"] == 3
    assert second["query"] == "UPDATE"
    assert second["pids"] == [10, 11]  # o cliente "outro" não entra


def test_history_point_says_which_session_gives_the_worst_state_and_the_query(
    store: SampleStore,
) -> None:
    """O ponto agrupado diz de qual sessão (pid) vêm o pior estado e a consulta."""
    store.record(
        1,
        T0,
        [
            session(pid=10, query="SELECT lenta", query_seconds=40),
            session(pid=11, state="idle_in_transaction", query="UPDATE x", query_seconds=2),
            session(pid=12, state="idle", state_seconds=5),
        ],
    )
    (bucket,) = store.history(1, KEY, since=T0, until=T0 + dt.timedelta(minutes=1))["buckets"]
    assert bucket["sessions"] == 3
    assert bucket["worst_pid"] == 11  # parada com transação é o pior estado
    # Estado e comando vêm da mesma sessão (a do pior estado), não da mais longa
    assert bucket["query_pid"] == bucket["worst_pid"] == 11
    assert bucket["query"] == "UPDATE x"
    assert bucket["query_state"] == "idle_in_transaction"


def test_rollback_is_the_worst_state_and_its_duration_is_kept(store: SampleStore) -> None:
    """Rollback tem estado próprio, vem antes das outras e
    o ponto diz quanto o rollback durou (primeira à última leitura seguida mais um intervalo)."""
    for n in range(4):  # 4 leituras seguidas em rollback = 90 s vistos + 30 s de intervalo
        store.record(
            1,
            T0 + dt.timedelta(seconds=30 * n),
            [
                session(pid=10, state="rolling_back", state_seconds=30 * n, query="INSERT INTO t"),
                session(pid=11, state="idle_in_transaction", query="UPDATE x"),
            ],
        )
    store.record(1, T0 + dt.timedelta(seconds=120), [session(pid=10, state="idle", query="")])
    history = store.history(1, KEY, since=T0, until=T0 + dt.timedelta(hours=1))
    first, *_, last = history["buckets"]
    assert first["state"] == "rolling_back"
    assert first["worst_pid"] == 10  # a sessão em rollback, não a parada com transação
    assert (first["rolling_back"], first["idle_in_transaction"]) == (1, 1)
    assert first["rollback_seconds"] == 120
    assert last["state"] == "idle"
    assert last["rollback_seconds"] is None  # o rollback já tinha terminado


def test_two_rollbacks_of_one_session_are_measured_apart(store: SampleStore) -> None:
    """Um rollback que termina e outro que começa depois não se somam."""
    states = ["rolling_back", "rolling_back", "idle", "rolling_back"]
    for n, state in enumerate(states):
        store.record(1, T0 + dt.timedelta(seconds=30 * n), [session(state=state)])
    history = store.history(1, KEY, since=T0, until=T0 + dt.timedelta(hours=1))
    assert [b["rollback_seconds"] for b in history["buckets"]] == [60, 60, None, 30]


def test_locked_rows_and_tables_are_kept_after_the_transaction_ends(store: SampleStore) -> None:
    """O histórico guarda só contagens e o ponto diz o maior
    número de linhas e tabelas travadas e a sessão de onde vem."""
    store.record(
        1,
        T0,
        [
            session(
                pid=10,
                state="idle_in_transaction",
                trx_rows_modified=900,
                trx_rows_locked=120,
                trx_tables_locked=2,
            ),
            session(
                pid=11,
                state="idle_in_transaction",
                trx_rows_modified=5,
                trx_rows_locked=7,
                trx_tables_locked=1,
            ),
            session(pid=12, state="idle"),
        ],
    )
    store.record(1, T0 + dt.timedelta(seconds=30), [session(pid=10, state="idle", query="")])
    first, last = store.history(1, KEY, since=T0, until=T0 + dt.timedelta(hours=1))["buckets"]
    assert (first["max_rows_modified"], first["max_rows_locked"], first["max_tables_locked"]) == (
        900,
        120,
        2,
    )
    assert first["locked_pid"] == 10  # a que mais mexeu em linhas
    assert (last["max_rows_locked"], last["max_tables_locked"], last["locked_pid"]) == (
        None,
        None,
        None,
    )
    columns = {r["name"] for r in store.db.query("PRAGMA table_info(client_samples)")}
    assert {"rows_modified", "rows_locked", "tables_locked"} <= columns


def test_postgres_has_only_approximate_tables_locked(store: SampleStore) -> None:
    """O PostgreSQL não conta linhas; só as tabelas com lock, sem inventar linhas."""
    store.record(1, T0, [session(state="idle_in_transaction", trx_tables_locked=3)])
    (bucket,) = store.history(1, KEY, since=T0, until=T0 + dt.timedelta(minutes=1))["buckets"]
    assert (bucket["max_rows_locked"], bucket["max_tables_locked"]) == (None, 3)
    (sample,), _ = store.session_samples(1, KEY, since=T0, until=T0 + dt.timedelta(minutes=1))
    assert (sample["rows_locked"], sample["tables_locked"]) == (None, 3)


def test_compaction_keeps_the_reading_that_locked_the_most(store: SampleStore) -> None:
    """Na compactação, por janela de 10 minutos fica a leitura com mais linhas."""
    for n, locked in enumerate([10, 5000, 30]):
        store.record(
            1,
            T0 + dt.timedelta(seconds=30 * n),
            [session(state="idle_in_transaction", state_seconds=999 - n, trx_rows_locked=locked)],
        )
    store.compact(T0 + dt.timedelta(days=2))
    ((kept,),) = [
        (r["rows_locked"],) for r in store.db.query("SELECT rows_locked FROM client_samples")
    ]
    assert kept == 5000


def test_session_samples_are_one_row_per_session_and_reading(store: SampleStore) -> None:
    store.record(1, T0, [session(pid=10), session(pid=11, state="idle", state_seconds=5)])
    store.record(1, T0 + dt.timedelta(seconds=30), [session(pid=10, query_seconds=33)])
    until = T0 + dt.timedelta(minutes=1)
    rows, truncated = store.session_samples(1, KEY, since=T0, until=until)
    assert truncated is False
    assert [(r["sampled_at"][11:19], r["pid"], r["state"]) for r in rows] == [
        ("10:00:30", 10, "active"),
        ("10:00:00", 10, "active"),
        ("10:00:00", 11, "idle"),
    ]
    assert rows[0]["seconds"] == 33
    assert rows[0]["query"] == "SELECT 1"
    assert rows[2]["query"] == ""  # a consulta de sessão parada não é guardada
    only, _ = store.session_samples(1, KEY, since=T0, until=until, pid=11)
    assert [r["pid"] for r in only] == [11]
    point, _ = store.session_samples(1, KEY, since=T0, until=T0 + dt.timedelta(seconds=10))
    assert {r["sampled_at"][11:19] for r in point} == {"10:00:00"}


def test_history_groups_many_samples_into_few_points(store: SampleStore) -> None:
    for i in range(0, 24 * 120):  # 24 h a cada 30 s
        store.record(1, T0 + dt.timedelta(seconds=30 * i), [session(query_seconds=i)])
    history = store.history(1, KEY, since=T0, until=T0 + dt.timedelta(hours=24))
    # O ponto tem um tamanho redondo (10 min), que a tela escreve por extenso
    assert len(history["buckets"]) == 144
    assert history["bucket_seconds"] == 600
    assert history["buckets"][0]["samples"] == 20
    assert history["buckets"][0]["max_seconds"] == 19


def test_bucket_size_is_round_and_keeps_the_period_under_the_point_limit() -> None:
    """1 h, 6 h, 24 h e 7 dias dão pontos de 15 s, 2 min, 10 min e 1 h."""
    from dbcheckup.sampling.store import MAX_BUCKETS, bucket_size  # noqa: PLC0415

    sizes = {h: bucket_size(h * 3600) for h in (1, 6, 24, 168)}
    assert sizes == {1: 15, 6: 120, 24: 600, 168: 3600}
    assert all(h * 3600 / size <= MAX_BUCKETS for h, size in sizes.items())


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


PG_ROW = (7, "app", "billing", "10.0.0.5", "shop", "active", "SELECT 1", 3, 3, None, 60, "", None)
FAST: SamplingSettings = {"interval_seconds": 0, "retention_days": 7, "max_rows": 500_000}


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
        "max_rows": 500_000,
        "interval_range": [5, 3600],
        "retention_range": [1, 90],
        "max_rows_range": [10_000, 5_000_000],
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


def test_history_sessions_command(api: BridgeApi) -> None:
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    now = dt.datetime.now(dt.UTC)
    SampleStore(get_database()).record(
        cid, now - dt.timedelta(minutes=5), [session(), session(pid=11)]
    )
    params = {"id": cid, "user": "app", "application": "billing", "client": "10.0.0.5:4000"}
    res = api.call("clients.history_sessions", params)
    assert res["ok"] is True, res
    assert sorted(r["pid"] for r in res["result"]["rows"]) == [10, 11]
    one = api.call("clients.history_sessions", {**params, "pid": 11})
    assert [r["pid"] for r in one["result"]["rows"]] == [11]
    assert (
        api.call("clients.history_sessions", {**params, "hours": 3})["error"]["code"]
        == "invalid_params"
    )
    assert (
        api.call("clients.history_sessions", {**params, "pid": "x"})["error"]["code"]
        == "invalid_params"
    )
    assert (
        api.call("clients.history_sessions", {**params, "start": "ontem"})["error"]["code"]
        == "invalid_params"
    )
    empty = api.call("clients.history_sessions", {**params, "start": now.isoformat()})
    assert empty["result"]["rows"] == []


# --- tamanho do histórico --------------------------------------------------------------


def test_stats_show_rows_size_and_period_per_connection(store: SampleStore) -> None:
    """Tamanho do histórico por conexão e do arquivo local."""
    store.record(1, T0 - dt.timedelta(hours=1), [session(), session(pid=11)])
    store.record(1, T0, [session()])
    stats = store.stats(1000)
    assert stats["rows"] == 3
    (conn,) = stats["connections"]
    assert conn["rows"] == 3
    assert conn["estimated_bytes"] > 3 * 80
    assert conn["oldest"] is not None
    assert conn["newest"] is not None
    assert conn["oldest"] < conn["newest"]
    assert stats["db_bytes"] > 0
    assert stats["max_rows"] == 1000


def test_clear_one_connection_or_all(store: SampleStore) -> None:
    """Limpar o de uma conexão ou todo."""
    with store.db.transaction() as conn:
        conn.execute(
            "INSERT INTO connections (id, name, engine, host, port, username) "
            "VALUES (2, 'd', 'mysql', 'h', 3306, 'u')"
        )
    store.record(1, T0, [session()])
    store.record(2, T0, [session(), session(pid=11)])
    assert store.clear(1) == 1
    assert (store.count(1), store.count(2)) == (0, 2)
    assert store.clear() == 2
    assert store.count() == 0


def test_compact_keeps_one_row_per_session_state_and_window(store: SampleStore) -> None:
    """Além de 24 h agrega em janelas de 10 min, mantendo o pior caso."""
    old = T0 - dt.timedelta(days=2)
    # 20 amostras de 30 s = 10 minutos da mesma sessão ativa, durações crescentes
    for i in range(20):
        store.record(
            1, old + dt.timedelta(seconds=30 * i), [session(query_seconds=i, state_seconds=i)]
        )
    store.record(1, T0 - dt.timedelta(hours=1), [session()])  # recente: não mexe
    removed = store.compact(T0)
    assert removed == 19
    assert store.count() == 2
    kept = store.db.query("SELECT seconds FROM client_samples ORDER BY sampled_at")
    assert kept[0]["seconds"] == 19


def test_enforce_limit_drops_the_oldest_rows(store: SampleStore) -> None:
    """Passou do limite, apaga as mais antigas até 90 %."""
    for i in range(20):
        store.record(1, T0 + dt.timedelta(minutes=i), [session()])
    assert store.enforce_limit(20) == 0
    assert store.enforce_limit(10) == 11  # sobra 9 (90 % de 10)
    assert store.count() == 9
    oldest = store.db.query("SELECT min(sampled_at) AS m FROM client_samples")[0]["m"]
    assert oldest.startswith("2026-12-15T10:11")


def test_maintain_respects_retention_and_vacuums_after_big_cleanups(
    store: SampleStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Retenção continua valendo; VACUUM só depois de limpeza grande."""
    vacuums: list[int] = []
    monkeypatch.setattr(store.db, "vacuum", lambda: vacuums.append(1))
    store.record(1, T0 - dt.timedelta(days=9), [session()])
    store.record(1, T0, [session()])
    small = store.maintain(T0, 7, 1000)
    assert small == {"expired": 1, "compacted": 0, "trimmed": 0, "vacuumed": False}
    assert vacuums == []
    monkeypatch.setattr("dbcheckup.sampling.store.VACUUM_AFTER_ROWS", 1)
    store.record(1, T0 - dt.timedelta(days=9), [session()])
    assert store.maintain(T0, 7, 1000)["vacuumed"] is True
    assert vacuums == [1]


def test_real_vacuum_runs_outside_a_transaction(store: SampleStore) -> None:
    """O VACUUM real do SQLite roda e devolve o espaço livre."""
    for i in range(200):
        store.record(1, T0 + dt.timedelta(seconds=i), [session(query="x" * 400, state="idle")])
    store.record(1, T0, [session(query="y" * 400)])
    store.clear()
    store.db.vacuum()
    assert store.db.file_stats()[1] == 0


def test_max_rows_is_a_setting_with_range() -> None:
    """Limite de linhas configurável, com faixa."""
    settings = SettingsStore()
    assert set_settings(settings, max_rows=20_000)["max_rows"] == 20_000
    with pytest.raises(ValueError, match="max_rows"):
        set_settings(settings, max_rows=5)


def test_history_commands(api: BridgeApi) -> None:
    """Comandos da ponte para ver, limpar e compactar."""
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    SampleStore(get_database()).record(cid, T0, [session(), session(pid=11)])
    stats = api.call("history.stats")["result"]
    assert stats["rows"] == 2
    assert stats["names"][str(cid)] == FORM["name"]
    compact = api.call("history.compact")["result"]
    assert compact["vacuumed"] is True
    cleared = api.call("history.clear", {"connection_id": cid})["result"]
    assert (cleared["deleted"], cleared["stats"]["rows"]) == (2, 0)


def test_history_of_the_whole_user_joins_programs_and_origins(store: SampleStore) -> None:
    """Programa e origem em None valem todos os do usuário."""
    store.record(
        1,
        T0,
        [
            session(pid=10),
            session(pid=11, application="psql", client="10.0.0.9:5000"),
            session(pid=12, user="outro"),
        ],
    )
    until = T0 + dt.timedelta(minutes=1)
    whole = ClientKey("app", None, None)
    (bucket,) = store.history(1, whole, since=T0, until=until)["buckets"]
    assert bucket["sessions"] == 2
    rows, _ = store.session_samples(1, whole, since=T0, until=until)
    assert sorted(r["pid"] for r in rows) == [10, 11]
    (only,) = store.history(1, KEY, since=T0, until=until)["buckets"]
    assert only["sessions"] == 1


def test_whole_user_history_tells_the_origin_of_each_session(store: SampleStore) -> None:
    """origem (sem porta) por ponto e por leitura."""
    store.record(
        1,
        T0,
        [
            session(pid=10, client="10.0.0.5:4001", state="idle"),
            session(pid=11, application="psql", client="10.0.0.9:5000", state="active"),
            session(pid=12, client="10.0.0.5:4002", state="idle"),
        ],
    )
    until = T0 + dt.timedelta(minutes=1)
    whole = ClientKey("app", None, None)
    (bucket,) = store.history(1, whole, since=T0, until=until)["buckets"]
    assert bucket["hosts"] == ["10.0.0.5", "10.0.0.9"]
    assert bucket["worst_pid"] == 11
    assert bucket["worst_host"] == "10.0.0.9"
    rows, _ = store.session_samples(1, whole, since=T0, until=until)
    origins = {r["pid"]: (r["application"], r["client_host"]) for r in rows}
    assert origins == {
        10: ("billing", "10.0.0.5"),
        11: ("psql", "10.0.0.9"),
        12: ("billing", "10.0.0.5"),
    }


def test_point_without_origin_has_no_hosts(store: SampleStore) -> None:
    """o banco sem origem informada não inventa uma."""
    store.record(1, T0, [session(client="")])
    key = ClientKey("app", None, None)
    (bucket,) = store.history(1, key, since=T0, until=T0 + dt.timedelta(minutes=1))["buckets"]
    assert (bucket["hosts"], bucket["worst_host"]) == ([], None)


def test_clients_seen_lists_who_was_recorded(store: SampleStore) -> None:
    """Quem aparece no histórico gravado, do visto há menos tempo ao mais antigo."""
    store.record(1, T0, [session(user="etl", application="", client="")])
    store.record(1, T0 + dt.timedelta(minutes=1), [session(), session(pid=11)])
    seen = store.clients_seen(1)
    assert [(c["user"], c["application"], c["client_host"], c["samples"]) for c in seen] == [
        ("app", "billing", "10.0.0.5", 2),
        ("etl", "", "", 1),
    ]
    assert seen[0]["last_seen"] == "2026-12-15T10:01:00+00:00"


def test_history_clients_command_and_whole_user(api: BridgeApi) -> None:
    """Lista quem foi gravado e abre o usuário sem programa e origem."""
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    now = dt.datetime.now(dt.UTC)
    SampleStore(get_database()).record(
        cid,
        now - dt.timedelta(minutes=5),
        [session(), session(pid=11, application="psql", client="10.0.0.9:5000")],
    )
    res = api.call("clients.history_clients", {"id": cid})
    assert res["ok"] is True, res
    assert sorted(c["application"] for c in res["result"]["clients"]) == ["billing", "psql"]
    whole = api.call("clients.history", {"id": cid, "user": "app"})["result"]
    assert (whole["application"], whole["client_host"]) == (None, None)
    assert whole["buckets"][0]["sessions"] == 2
    rows = api.call("clients.history_sessions", {"id": cid, "user": "app"})["result"]["rows"]
    assert sorted(r["pid"] for r in rows) == [10, 11]
    missing = api.call("clients.history_clients", {"id": 999})
    assert missing["error"]["code"] == "connection_not_found"
