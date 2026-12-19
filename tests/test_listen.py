"""Escuta de tabelas: coleta com sessão simulada nos dois bancos, gravação local, thread e
comandos da ponte."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.clients import ClientSession
from dbcheckup.dbaccess import (
    DbAccessError,
    ErrorKind,
    ServerVersion,
    parse_mysql_version,
    parse_postgres_version,
)
from dbcheckup.listen import (
    IoCounters,
    Listener,
    ListenEvent,
    ListenSetError,
    ListenStore,
    bucket_seconds_for,
    build_listen_report,
    build_timeline,
    collect,
    deltas,
    heavy_for_tables,
    listener_manager,
    probe_sources,
    read_io,
    tables_in_sql,
    wanted_tables,
)
from dbcheckup.listen import reading as collect_module
from dbcheckup.sampling import SamplingSettings
from dbcheckup.storage import get_database

T0 = dt.datetime(2026, 12, 17, 10, 0, 0, tzinfo=dt.UTC)
SETTINGS: SamplingSettings = {"interval_seconds": 30, "retention_days": 7, "max_rows": 1000}


def client(pid: int, query: str, **change: Any) -> ClientSession:
    base: ClientSession = {
        "pid": pid,
        "user": "app",
        "application": "billing",
        "client": "10.0.0.5:51000",
        "database": "shop",
        "state": "active",
        "state_raw": "active",
        "query": query,
        "query_seconds": 1,
        "state_seconds": 1,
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


class FakeSession:
    """Responde por trecho do SQL: `answers` mapeia um trecho para linhas ou um erro."""

    def __init__(self, version: ServerVersion, answers: dict[str, Any] | None = None) -> None:
        self._version = version
        self.answers = answers or {}
        self.read_only = True
        self.closed = False

    @property
    def server_version(self) -> ServerVersion:
        return self._version

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        for needle, answer in self.answers.items():
            if needle in sql:
                if isinstance(answer, Exception):
                    raise answer
                return list(answer)
        return []

    def close(self) -> None:
        self.closed = True


def event(**change: Any) -> ListenEvent:
    base: ListenEvent = {
        "kind": "lock",
        "table": "shop.orders",
        "pid": 1,
        "user": "u",
        "host": "h",
        "application": "a",
        "state": "active",
        "detail": "IX",
        "sql": "x",
    }
    base.update(change)  # type: ignore[typeddict-item]
    return base


def pg(answers: dict[str, Any] | None = None) -> FakeSession:
    return FakeSession(parse_postgres_version(170012), answers)


def my(answers: dict[str, Any] | None = None) -> FakeSession:
    return FakeSession(parse_mysql_version("8.4.3"), answers)


def with_clients(monkeypatch: pytest.MonkeyPatch, sessions: list[ClientSession]) -> None:
    monkeypatch.setattr(
        collect_module,
        "read_clients",
        lambda session: {"engine": "x", "sessions": sessions, "truncated": False},
    )


# --- leitura de SQL ----------------------------------------------------------------------------


def test_tables_in_sql_matches_by_name_or_schema() -> None:
    wanted = wanted_tables(["shop.orders", "shop.items"])
    assert tables_in_sql("SELECT * FROM orders o JOIN shop.items i ON 1=1", wanted) == [
        "shop.orders",
        "shop.items",
    ]
    assert tables_in_sql("SELECT * FROM other.orders", wanted) == []
    assert tables_in_sql("SELECT 1", wanted) == []


# --- coleta nos dois bancos --------------------------------------------------------------------


def test_collect_postgres_sessions_and_locks(monkeypatch: pytest.MonkeyPatch) -> None:
    with_clients(
        monkeypatch,
        [
            client(11, "UPDATE shop.orders SET total = 1"),
            client(12, "SELECT * FROM customers"),
            client(13, "SELECT 1", state="idle_in_transaction"),
            client(14, "SELECT * FROM shop.orders", state="idle"),
            client(99, "SELECT * FROM shop.orders", own=True),
        ],
    )
    session = pg(
        {
            "pg_locks": [
                (11, "shop", "orders", "RowExclusiveLock", True),
                (13, "shop", "orders", "AccessExclusiveLock", True),
                (12, "shop", "orders", "RowShareLock", False),
                (12, "shop", "customers", "RowShareLock", True),
            ]
        }
    )
    found = collect(session, ["shop.orders"])  # type: ignore[arg-type]
    pairs = {(e["kind"], e["pid"], e["table"]) for e in found["events"]}
    assert pairs == {
        ("access", 11, "shop.orders"),
        ("lock", 11, "shop.orders"),
        ("lock", 13, "shop.orders"),
        ("wait", 12, "shop.orders"),
    }
    lock = next(e for e in found["events"] if e["kind"] == "lock" and e["pid"] == 13)
    assert lock["detail"] == "AccessExclusiveLock"
    assert (lock["user"], lock["host"]) == ("app", "10.0.0.5")
    assert lock["application"] == "billing"
    assert found["notes"] == []


def test_collect_mysql_row_and_metadata_locks(monkeypatch: pytest.MonkeyPatch) -> None:
    with_clients(
        monkeypatch,
        [
            client(21, "DELETE FROM orders WHERE id = 1"),
            client(22, "ALTER TABLE shop.orders ADD x INT"),
        ],
    )
    session = my(
        {
            "metadata_locks": [
                (22, "shop", "orders", "EXCLUSIVE", "PENDING"),
                (21, "shop", "orders", "SHARED_WRITE", "GRANTED"),
                (21, "shop", "other", "SHARED_READ", "GRANTED"),
            ],
            "data_locks": [(21, "shop", "orders", "IX", "GRANTED")],
        }
    )
    found = collect(session, ["shop.orders"])  # type: ignore[arg-type]
    pairs = {(e["kind"], e["pid"]) for e in found["events"]}
    assert pairs == {("access", 21), ("access", 22), ("mdl", 21), ("mdl_wait", 22), ("lock", 21)}


def test_collect_notes_what_the_server_hides(monkeypatch: pytest.MonkeyPatch) -> None:
    with_clients(
        monkeypatch, [client(5, "<insufficient privilege>"), client(6, "SELECT * FROM orders")]
    )
    denied = DbAccessError(ErrorKind.PERMISSION_DENIED, "denied")
    found = collect(pg({"pg_locks": denied}), ["shop.orders"])  # type: ignore[arg-type]
    assert found["notes"] == ["query_hidden", "locks_unavailable"]
    # a sessão 6 continua aparecendo como acesso, só os locks faltam
    assert [(e["kind"], e["pid"]) for e in found["events"]] == [("access", 6)]


def test_probe_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    denied = DbAccessError(ErrorKind.PERMISSION_DENIED, "x")
    full = probe_sources(pg({"pg_extension": [(1,)], "pg_stat_statements LIMIT": [(1,)]}))  # type: ignore[arg-type]
    assert full == {"locks": True, "statements": True, "io": True}
    no_ext = probe_sources(pg({"pg_extension": []}))  # type: ignore[arg-type]
    assert no_ext["statements"] is False
    assert no_ext["locks"] is True
    mysql = probe_sources(my({"performance_schema": denied}))  # type: ignore[arg-type]
    assert mysql == {"locks": False, "statements": False, "io": False}


# --- gravação local ----------------------------------------------------------------------------


@pytest.fixture
def store() -> ListenStore:
    db = get_database()
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO connections (id, name, engine, host, port, username) "
            "VALUES (1, 'c', 'mysql', 'h', 3306, 'u')"
        )
    return ListenStore(db)


def test_set_crud_and_validation(store: ListenStore) -> None:
    saved = store.save_set(1, "  Pedidos ", ["shop.orders", "shop.items", "shop.orders"], now=T0)
    assert saved["name"] == "Pedidos"
    assert saved["tables"] == ["shop.orders", "shop.items"]
    with pytest.raises(ListenSetError, match="nome"):
        store.save_set(1, " ", ["a.b"])
    with pytest.raises(ListenSetError, match="tabela"):
        store.save_set(1, "x", [])
    with pytest.raises(ListenSetError, match="Já existe"):
        store.save_set(1, "Pedidos", ["a.b"])
    renamed = store.save_set(1, "Vendas", ["shop.orders"], set_id=saved["id"])
    assert renamed["tables"] == ["shop.orders"]
    assert [s["name"] for s in store.sets(1)] == ["Vendas"]
    assert store.delete_set(saved["id"]) is True
    assert store.sets(1) == []


def test_events_record_filter_purge_and_limit(store: ListenStore) -> None:
    s = store.save_set(1, "S", ["shop.orders"], now=T0)
    ev = event()
    store.record(s["id"], T0, [ev, event(kind="wait", pid=2)])
    store.record(s["id"], T0 + dt.timedelta(minutes=5), [event(kind="access")])
    got, truncated = store.events(s["id"], since=T0, until=T0 + dt.timedelta(hours=1))
    assert len(got) == 3
    assert not truncated
    assert got[0]["kind"] == "access"  # mais novo primeiro
    only_wait, _ = store.events(s["id"], since=T0, until=T0 + dt.timedelta(hours=1), kind="wait")
    assert [e["pid"] for e in only_wait] == [2]
    _, cut = store.events(s["id"], since=T0, until=T0 + dt.timedelta(hours=1), limit=2)
    assert cut is True
    assert store.purge(T0 + dt.timedelta(days=8), 7) == 3
    store.record(s["id"], T0, [ev] * 10)
    assert store.enforce_limit(5) == 6
    assert store.count(s["id"]) == 4
    # apagar o conjunto apaga os eventos
    store.delete_set(s["id"])
    assert store.count() == 0


# --- thread ------------------------------------------------------------------------------------


def test_listener_reads_records_and_reports_errors(
    store: ListenStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    listen_set = store.save_set(1, "S", ["shop.orders"], now=T0)
    with_clients(monkeypatch, [client(7, "SELECT * FROM shop.orders")])
    session = pg({"pg_locks": []})
    opened: list[FakeSession] = []

    def opener() -> Any:
        opened.append(session)
        return session

    listener = Listener(
        listen_set,
        opener,
        store,
        lambda: SETTINGS,
        now=lambda: T0,
    )
    listener.read_once()
    assert (listener.reads, listener.events) == (1, 1)
    assert listener.last_error is None
    assert store.count(listen_set["id"]) == 1
    assert listener.status()["last_read_at"] == "2026-12-17T10:00:00+00:00"

    def boom(_session: Any, _tables: list[str]) -> Any:
        raise DbAccessError(ErrorKind.CONNECTION_LOST, "lost")

    monkeypatch.setattr("dbcheckup.listen.listener.collect", boom)
    listener.read_once()
    assert listener.last_error == ErrorKind.CONNECTION_LOST
    assert session.closed  # a sessão caída é descartada


def test_manager_stops_by_connection(store: ListenStore, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Listener, "start", lambda self: None)
    first = store.save_set(1, "A", ["a.b"])
    second = store.save_set(1, "B", ["a.c"])
    for item in (first, second):
        listener_manager().start(Listener(item, pg, store, lambda: SETTINGS))  # type: ignore[arg-type]
    assert listener_manager().running_ids() == sorted([first["id"], second["id"]])
    assert listener_manager().stop_connection(1) == 2
    assert listener_manager().running_ids() == []


# --- ponte -------------------------------------------------------------------------------------

FORM = {
    "name": "PG", "engine": "postgresql", "host": "localhost", "port": 5432,
    "username": "u", "database": "shop",
}  # fmt: skip


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> BridgeApi:
    monkeypatch.setattr(
        "dbcheckup.bridge.commands.probe", lambda params: parse_postgres_version(170012)
    )
    monkeypatch.setattr(Listener, "start", lambda self: setattr(self, "started_at", T0))
    return BridgeApi()


def test_bridge_set_lifecycle(api: BridgeApi) -> None:
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    created = api.call("listen.save_set", {"id": cid, "name": "Pedidos", "tables": ["shop.orders"]})
    assert created["ok"] is True
    set_id = created["result"]["sets"][0]["id"]
    # sem conexão ligada não dá para ouvir
    refused = api.call("listen.start", {"id": cid, "set_id": set_id})
    assert refused["error"]["code"] == "connection_not_live"
    api.call("connections.open", {"id": cid})
    started = api.call("listen.start", {"id": cid, "set_id": set_id})
    assert started["result"]["statuses"][0]["running"] is False  # thread desligada nos testes
    assert listener_manager().get(set_id) is not None
    # fechar a conexão para a escuta
    api.call("connections.close", {"id": cid})
    assert listener_manager().get(set_id) is None
    bad = api.call("listen.save_set", {"id": cid, "name": "", "tables": ["a.b"]})
    assert bad["error"]["code"] == "invalid_params"
    api.call("listen.delete_set", {"id": cid, "set_id": set_id})
    assert api.call("listen.sets", {"id": cid})["result"]["sets"] == []


def test_bridge_events(api: BridgeApi) -> None:
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    set_id = api.call("listen.save_set", {"id": cid, "name": "S", "tables": ["shop.orders"]})[
        "result"
    ]["sets"][0]["id"]
    now = dt.datetime.now(dt.UTC)
    ListenStore(get_database()).record(
        set_id,
        now,
        [event()],
    )
    res = api.call("listen.events", {"id": cid, "set_id": set_id, "hours": 1})["result"]
    assert [e["kind"] for e in res["events"]] == ["lock"]
    assert api.call("listen.events", {"id": cid, "set_id": set_id, "hours": 5})["ok"] is False
    assert api.call("listen.events", {"id": cid, "set_id": 999})["error"]["code"] == (
        "listen_set_not_found"
    )


# --- I/O por tabela ---------------------------------------------------------------------


def test_read_io_postgres_and_mysql() -> None:
    wanted = ["shop.orders"]
    pg_rows = [("shop", "orders", 500, 40, 7), ("shop", "other", 1, 1, 1)]
    assert read_io(pg({"pg_stat_user_tables": pg_rows}), wanted) == {  # type: ignore[arg-type]
        "shop.orders": IoCounters(500, 40, 7)
    }
    my_rows = [("shop", "orders", 900, 30, 0), ("mysql", "user", 5, 5, 0)]
    assert read_io(my({"table_io_waits": my_rows}), wanted) == {  # type: ignore[arg-type]
        "shop.orders": IoCounters(900, 30, 0)
    }


def test_deltas_between_readings_and_counter_reset() -> None:
    first = {"s.a": IoCounters(100, 10, 5), "s.b": IoCounters(7, 0, 0)}
    assert deltas(None, first) == []
    second = {"s.a": IoCounters(160, 12, 5), "s.b": IoCounters(7, 0, 0), "s.c": IoCounters(1, 1, 1)}
    # sem movimento (s.b) e sem leitura anterior (s.c) ficam de fora
    assert deltas(first, second) == [{"table": "s.a", "reads": 60, "writes": 2, "disk_reads": 0}]
    reset = {"s.a": IoCounters(3, 1, 0)}
    assert deltas(second, reset) == [{"table": "s.a", "reads": 3, "writes": 1, "disk_reads": 0}]


def test_listener_records_io_as_difference_and_warns_when_unreadable(
    store: ListenStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    listen_set = store.save_set(1, "S", ["shop.orders"], now=T0)
    with_clients(monkeypatch, [])
    session = pg({"pg_stat_user_tables": [("shop", "orders", 100, 10, 0)]})
    clock = [T0]
    listener = Listener(
        listen_set,
        lambda: session,  # type: ignore[arg-type,return-value]
        store,
        lambda: SETTINGS,
        now=lambda: clock[0],
    )
    listener.read_once()  # a primeira leitura só marca o ponto de partida
    assert store.io_rows(listen_set["id"], since=T0, until=T0 + dt.timedelta(hours=1)) == []
    session.answers["pg_stat_user_tables"] = [("shop", "orders", 160, 12, 3)]
    clock[0] = T0 + dt.timedelta(seconds=30)
    listener.read_once()
    rows = store.io_rows(listen_set["id"], since=T0, until=T0 + dt.timedelta(hours=1))
    assert [(r["table"], r["reads"], r["writes"], r["disk_reads"]) for r in rows] == [
        ("shop.orders", 60, 2, 3)
    ]
    assert listener.io_rows == 1
    totals = store.io_totals(listen_set["id"], since=T0, until=T0 + dt.timedelta(hours=1))
    assert totals == [{"table": "shop.orders", "reads": 60, "writes": 2, "disk_reads": 3}]
    # servidor sem permissão: avisa e a escuta segue
    session.answers["pg_stat_user_tables"] = DbAccessError(ErrorKind.PERMISSION_DENIED)
    listener.read_once()
    assert "io_unavailable" in listener.notes
    assert listener.last_error is None


# --- consultas pesadas do conjunto ------------------------------------------------------


def heavy(key: str, total: float, calls: int = 1) -> dict[str, Any]:
    return {
        "rank": 1, "key": key, "schema": "shop", "user": None, "sql": key, "sample_sql": None,
        "calls": calls, "total_ms": total, "mean_ms": total / calls, "max_ms": total,
        "rows": 0, "rows_read": 0, "no_index_calls": None, "tables": [], "truncated": False,
        "first_seen": None, "last_seen": None,
    }  # fmt: skip


def fake_ranking(queries: list[dict[str, Any]], **change: Any) -> dict[str, Any]:
    return {
        "engine": "postgresql", "available": True, "reason": None, "howto": None,
        "intervention": None, "since": None, "until": "x", "sort": "total_time", "limit": 20,
        "table": None, "include_system": False, "accumulated": True, "rows_read_kind": "blocks",
        "candidates": 0, "matched": len(queries), "hidden": 0, "queries": queries, **change,
    }  # fmt: skip


def test_heavy_for_tables_merges_by_query_and_sorts(monkeypatch: pytest.MonkeyPatch) -> None:
    per_table = {
        "shop.orders": [heavy("A", 500), heavy("B", 100)],
        "shop.items": [heavy("A", 500), heavy("C", 900)],
    }

    def fake(_session: Any, *, sort: str, limit: int, table: str | None) -> Any:
        assert sort == "total_time"
        assert table is not None
        return fake_ranking(per_table[table])

    monkeypatch.setattr("dbcheckup.listen.heavy.read_heavy_queries", fake)
    result = heavy_for_tables(pg(), ["shop.orders", "shop.items"], limit=2)  # type: ignore[arg-type]
    assert [(q["rank"], q["key"]) for q in result["queries"]] == [(1, "C"), (2, "A")]
    assert result["matched"] == 3
    assert result["table"] == "shop.orders, shop.items"


def test_heavy_for_tables_reports_missing_source(monkeypatch: pytest.MonkeyPatch) -> None:
    off = fake_ranking([], available=False, reason="pgss_missing")
    monkeypatch.setattr("dbcheckup.listen.heavy.read_heavy_queries", lambda *a, **k: off)
    result = heavy_for_tables(pg(), ["shop.orders"])  # type: ignore[arg-type]
    assert (result["available"], result["reason"]) == (False, "pgss_missing")
    with pytest.raises(ValueError, match="ao menos uma tabela"):
        heavy_for_tables(pg(), [])  # type: ignore[arg-type]


def test_bridge_io_and_queries(api: BridgeApi, monkeypatch: pytest.MonkeyPatch) -> None:
    from contextlib import contextmanager  # noqa: PLC0415

    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    set_id = api.call("listen.save_set", {"id": cid, "name": "S", "tables": ["shop.orders"]})[
        "result"
    ]["sets"][0]["id"]
    now = dt.datetime.now(dt.UTC)
    ListenStore(get_database()).record_io(
        set_id, now, [{"table": "shop.orders", "reads": 5, "writes": 1, "disk_reads": 0}]
    )
    res = api.call("listen.io", {"id": cid, "set_id": set_id, "hours": 1})["result"]
    assert res["totals"] == [{"table": "shop.orders", "reads": 5, "writes": 1, "disk_reads": 0}]
    assert len(res["rows"]) == 1
    other = api.call("listen.io", {"id": cid, "set_id": set_id, "hours": 1, "table": "x.y"})
    assert other["result"]["totals"] == []

    @contextmanager
    def fake_session(_id: int, _password: str | None) -> Any:
        yield {"session": pg()}

    seen: dict[str, Any] = {}

    def fake_heavy(session: Any, tables: list[str], **kw: Any) -> Any:
        seen.update(tables=tables, **kw)
        return fake_ranking([heavy("A", 1)])

    monkeypatch.setattr("dbcheckup.bridge.commands._diagnostic_session", fake_session)
    monkeypatch.setattr("dbcheckup.bridge.commands.heavy_for_tables", fake_heavy)
    out = api.call("listen.queries", {"id": cid, "set_id": set_id, "sort": "calls", "limit": 5})
    assert out["ok"] is True
    assert seen == {"tables": ["shop.orders"], "sort": "calls", "limit": 5}
    bad = api.call("listen.queries", {"id": cid, "set_id": set_id, "sort": "nope"})
    assert bad["error"]["code"] == "invalid_params"


# --- linha do tempo e relatório ---------------------------------------------------------


def seed_period(store: ListenStore) -> tuple[Any, dt.datetime]:
    """Um conjunto com eventos e I/O em duas janelas de 30 s."""
    listen_set = store.save_set(1, "Pedidos", ["shop.orders", "shop.items"], now=T0)
    set_id = listen_set["id"]
    store.record(
        set_id,
        T0,
        [event(kind="access", pid=1), event(kind="lock", pid=1), event(kind="wait", pid=2)],
    )
    store.record(
        set_id,
        T0 + dt.timedelta(seconds=40),
        [event(kind="mdl_wait", pid=3, table="shop.items", user="ana")],
    )
    store.record_io(
        set_id, T0 + dt.timedelta(seconds=40), [
            {"table": "shop.orders", "reads": 50, "writes": 4, "disk_reads": 0}
        ],
    )  # fmt: skip
    return listen_set, T0 + dt.timedelta(minutes=2)


def test_bucket_size_keeps_the_period_in_few_points() -> None:
    end = T0 + dt.timedelta(hours=1)
    assert bucket_seconds_for(T0, end) == 30
    assert bucket_seconds_for(T0, T0 + dt.timedelta(hours=24)) == 1800
    assert bucket_seconds_for(T0, T0 + dt.timedelta(days=7)) == 7200
    assert bucket_seconds_for(T0, T0 + dt.timedelta(days=60)) == 21600


def test_timeline_aggregates_events_and_io_per_window(store: ListenStore) -> None:
    listen_set, end = seed_period(store)
    counts = store.event_counts(listen_set["id"], since=T0, until=end, bucket_seconds=30)
    io = store.io_rows(listen_set["id"], since=T0, until=end)
    timeline = build_timeline(listen_set["tables"], T0, end, 30, counts, io)
    assert len(timeline["points"]) == 4  # as janelas vazias aparecem
    first, second, third = timeline["points"][:3]
    assert first["total"] == {"access": 1, "locks": 1, "waits": 1, "reads": 0, "writes": 0}
    assert second["tables"]["shop.items"]["waits"] == 1  # mdl_wait conta como espera
    assert second["tables"]["shop.orders"]["reads"] == 50
    assert third["total"] == {"access": 0, "locks": 0, "waits": 0, "reads": 0, "writes": 0}
    assert timeline["totals"]["shop.orders"] == {
        "access": 1, "locks": 1, "waits": 1, "reads": 50, "writes": 4,
    }  # fmt: skip
    assert timeline["points"][0]["start"] == "2026-12-17T10:00:00+00:00"
    assert timeline["points"][1]["end"] == "2026-12-17T10:01:00+00:00"
    only = store.event_counts(
        listen_set["id"], since=T0, until=end, bucket_seconds=30, table="shop.items"
    )
    assert [(c["bucket"], c["kind"]) for c in only] == [(1, "mdl_wait")]


def test_top_actors_orders_by_waits_then_locks(store: ListenStore) -> None:
    listen_set, end = seed_period(store)
    actors = store.top_actors(listen_set["id"], since=T0, until=end)
    assert (actors[0]["user"], actors[0]["waits"]) == ("u", 1)
    assert {a["user"] for a in actors} == {"u", "ana"}


def test_report_has_summary_actors_and_busiest_windows(store: ListenStore) -> None:
    listen_set, end = seed_period(store)
    counts = store.event_counts(listen_set["id"], since=T0, until=end, bucket_seconds=30)
    timeline = build_timeline(
        listen_set["tables"],
        T0,
        end,
        30,
        counts,
        store.io_rows(listen_set["id"], since=T0, until=end),
    )
    actors = [dict(a) for a in store.top_actors(listen_set["id"], since=T0, until=end)]
    out = build_listen_report(
        dict(timeline),
        actors,
        dict(listen_set),
        {"name": "PG"},
        "pt",
        "2026-12-17T10:05:00+00:00",
        30,
    )
    assert out["filename"].startswith("dbcheckup-escuta-pg-")
    assert out["filename"].endswith(".md")
    md = out["markdown"]
    for text in (
        "Escuta de tabelas",
        "Resumo por tabela",
        "shop.orders",
        "Quem mais apareceu",
        "Linha do tempo",
    ):
        assert text in md
    assert "<html" in out["html"]
    english = build_listen_report(
        dict(timeline),
        actors,
        dict(listen_set),
        {"name": "PG"},
        "en",
        "2026-12-17T10:05:00+00:00",
        30,
    )
    assert "Summary per table" in english["markdown"]


def test_report_of_an_empty_period_says_nothing_was_recorded(store: ListenStore) -> None:
    listen_set = store.save_set(1, "Vazio", ["shop.orders"], now=T0)
    end = T0 + dt.timedelta(hours=1)
    timeline = build_timeline(listen_set["tables"], T0, end, 60, [], [])
    out = build_listen_report(
        dict(timeline), [], dict(listen_set), {"name": "PG"}, "pt", "2026-12-17T11:00:00+00:00", 30
    )
    assert "Nada foi gravado" in out["markdown"]
    assert "Resumo por tabela" not in out["markdown"]


def test_bridge_timeline_and_report(api: BridgeApi) -> None:
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    set_id = api.call("listen.save_set", {"id": cid, "name": "S", "tables": ["shop.orders"]})[
        "result"
    ]["sets"][0]["id"]
    now = dt.datetime.now(dt.UTC)
    store = ListenStore(get_database())
    store.record(set_id, now - dt.timedelta(minutes=5), [event(kind="wait")])
    store.record_io(
        set_id,
        now - dt.timedelta(minutes=5),
        [{"table": "shop.orders", "reads": 9, "writes": 1, "disk_reads": 0}],
    )
    res = api.call("listen.timeline", {"id": cid, "set_id": set_id, "hours": 1})["result"]
    assert res["bucket_seconds"] == 30
    assert res["totals"]["shop.orders"]["waits"] == 1
    assert res["totals"]["shop.orders"]["reads"] == 9
    only = api.call("listen.timeline", {"id": cid, "set_id": set_id, "hours": 1, "table": "x.y"})
    assert only["result"]["totals"] == {
        "x.y": {"access": 0, "locks": 0, "waits": 0, "reads": 0, "writes": 0}
    }
    report = api.call("listen.report", {"id": cid, "set_id": set_id, "hours": 1})["result"]
    assert report["filename"].endswith(".md")
    assert "shop.orders" in report["markdown"]
    assert report["partial"] is False
    missing = api.call("listen.report", {"id": cid, "set_id": 999})
    assert missing["error"]["code"] == "listen_set_not_found"
