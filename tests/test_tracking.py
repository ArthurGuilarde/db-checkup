"""Acompanhar consulta: armazenamento, linha de base, sugestões, coleta nos dois bancos com
sessão falsa e comandos da ponte."""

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
from dbcheckup.queries import HeavyQuery, read_heavy_queries
from dbcheckup.sampling import Sampler, SampleStore, SamplingSettings
from dbcheckup.storage import get_database
from dbcheckup.tracking import (
    TrackingCollector,
    TrackingError,
    TrackingStore,
    VersionInput,
    build_detail,
    compare_versions,
    executions_csv,
    executions_from_samples,
    normalize,
    probe_sources,
    same_statement,
    session_digest,
    suggest_join,
    suggest_previous,
    write_target,
)

T0 = dt.datetime(2026, 12, 18, 10, 0, 0, tzinfo=dt.UTC)
SLOW = "INSERT INTO ic_ferramentas.f_CartaoICP (a, b) SELECT a, b FROM src WHERE x = ?"
FAST = (
    "INSERT INTO ic_ferramentas.f_CartaoICP (a, b) SELECT s.a, s.b FROM src s JOIN k ON k.id = s.id"
)
D_SLOW, D_FAST = "a" * 64, "b" * 64
MY = parse_mysql_version("8.0.42")
PG = parse_postgres_version(170012)


class Fake:
    """Responde pelo primeiro trecho do SQL; `answers` aceita linhas, erro ou função dos params."""

    def __init__(self, version: ServerVersion, answers: dict[str, Any] | None = None) -> None:
        self._version = version
        self.answers: dict[str, Any] = answers or {}
        self.read_only = True
        self.closed = False
        self.sent: list[tuple[str, tuple[Any, ...]]] = []

    @property
    def server_version(self) -> ServerVersion:
        return self._version

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        self.sent.append((sql, params))
        for needle, answer in self.answers.items():
            if needle in sql:
                if isinstance(answer, Exception):
                    raise answer
                if callable(answer):
                    return list(answer(params))
                return list(answer)
        return []

    def close(self) -> None:
        self.closed = True


def client(**change: Any) -> ClientSession:
    base: ClientSession = {
        "pid": 10,
        "user": "app",
        "application": "etl",
        "client": "10.0.0.5:51000",
        "database": "ic_ferramentas",
        "state": "active",
        "state_raw": "Query",
        "query": SLOW,
        "query_seconds": 5,
        "state_seconds": 5,
        "xact_seconds": 5,
        "connected_seconds": None,
        "wait": "",
        "trx_rows_modified": None,
        "trx_rows_locked": None,
        "trx_tables_locked": None,
        "own": False,
    }
    base.update(change)  # type: ignore[typeddict-item]
    return base


def version(digest: str | None, sql: str, **change: Any) -> VersionInput:
    base: VersionInput = {
        "key": f"k-{digest}",
        "digest": digest,
        "schema": "ic_ferramentas",
        "sql": sql,
        "tables": [{"schema": "ic_ferramentas", "name": "f_CartaoICP"}],
        "calls": 0,
        "mean_ms": 0.0,
        "max_ms": 0.0,
        "rows_read": 0,
    }
    base.update(change)  # type: ignore[typeddict-item]
    return base


@pytest.fixture
def store() -> TrackingStore:
    db = get_database()
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO connections (id, name, engine, host, port, username) "
            "VALUES (1, 'c', 'mysql', 'h', 3306, 'u')"
        )
    return TrackingStore(db)


def make(store: TrackingStore, **change: Any) -> tuple[int, dict[str, int]]:
    """Acompanhamento com a versão ruim (anterior, resumo importado) e a nova (atual)."""
    tracking_id = store.create(
        1,
        "Carga CartaoICP",
        version(D_FAST, FAST),
        previous=version(
            D_SLOW, SLOW, calls=1, mean_ms=18435000.0, max_ms=18435000.0, rows_read=9_000_000
        ),
        now=T0,
        **change,
    )
    ids = {f"v{v['number']}": v["id"] for v in store.versions(tracking_id)}
    return tracking_id, ids


# --- armazenamento ---------------------------------------------------------------------


def test_tables_hold_trackings_versions_and_executions_without_values(store: TrackingStore) -> None:
    """Só contagens e texto normalizado; o exemplo sai sem valores."""
    tid, ids = make(store)
    sample = "INSERT INTO t (email) VALUES ('segredo@cliente.com') /* 12345 */ WHERE id = 987654"
    store.add_version(tid, version("c" * 64, FAST + " v3", sample_sql=sample), now=T0)
    store.record_executions(
        1,
        tid,
        [
            {
                "version_id": ids["v1"],
                "started_at": T0,
                "ended_at": T0 + dt.timedelta(seconds=5),
                "duration_ms": 5000,
                "rows_locked": 10,
                "origin": "history",
                "source_key": "x",
            }
        ],
    )
    names = {
        r[0] for r in get_database().query("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert {"trackings", "tracking_versions", "tracking_executions"} <= names
    dump = " ".join(
        str(c)
        for table in (
            "trackings",
            "tracking_versions",
            "tracking_executions",
            "tracking_suggestions",
        )
        for row in get_database().query(f"SELECT * FROM {table}")
        for c in tuple(row)
    )
    assert "segredo" not in dump
    assert "987654" not in dump
    third = store.versions(tid)[-1]
    assert third["example"] is not None
    assert "?" in third["example"]
    # a versão guarda o resumo importado e o papel
    assert [v["role"] for v in store.versions(tid)] == ["older", "previous", "current"]
    assert store.versions(tid)[0]["base_executions"] == 1


def test_validations(store: TrackingStore) -> None:
    make(store)
    with pytest.raises(TrackingError):
        store.create(1, "Carga CartaoICP", version(D_FAST, FAST))  # nome repetido
    with pytest.raises(TrackingError):
        store.create(1, " ", version(D_FAST, FAST))
    with pytest.raises(TrackingError):
        store.create(1, "x", version(D_FAST, FAST), mode="text", snippet="")
    with pytest.raises(TrackingError):
        store.add_version(1, version(D_FAST, FAST))  # já é versão


def test_remove_version_recomputes_roles(store: TrackingStore) -> None:
    tid, ids = make(store)
    store.remove_version(tid, ids["v2"])
    assert [(v["number"], v["role"]) for v in store.versions(tid)] == [(1, "current")]
    with pytest.raises(TrackingError):
        store.remove_version(tid, ids["v1"])  # a última fica


# --- digest na aba Consultas -----------------------------------------------------------


def test_heavy_queries_carry_the_server_digest() -> None:
    """MySQL DIGEST e PostgreSQL queryid, sem mudar o resto."""
    my = Fake(
        MY,
        {
            "setup_consumers": [("statements_digest", "YES")],
            "events_statements_summary_by_digest": [
                (
                    "shop",
                    "SELECT ?",
                    "SELECT 1",
                    3,
                    3e9,
                    1e9,
                    2e9,
                    3,
                    30,
                    0,
                    1700000000,
                    1700000100,
                    D_SLOW,
                )
            ],
        },
    )
    my.answers = {
        "events_statements_summary_by_digest": my.answers["events_statements_summary_by_digest"],
        "setup_consumers": [("x", "YES")],
    }
    out = read_heavy_queries(my, now=T0)  # type: ignore[arg-type]
    assert out["queries"][0]["digest"] == D_SLOW
    assert out["queries"][0]["calls"] == 3
    pg = Fake(
        PG,
        {
            "pg_extension": [(1,)],
            "FROM pg_stat_statements s": [
                ("app", "shop", "SELECT 1 FROM orders", 4, 40.0, 10.0, 12.0, 4, 100, "-12345")
            ],
        },
    )
    out = read_heavy_queries(pg, now=T0)  # type: ignore[arg-type]
    assert out["queries"][0]["digest"] == "-12345"


def test_heavy_queries_without_digest_column_still_work() -> None:
    """Linhas antigas (sem a coluna nova) não quebram a leitura."""
    my = Fake(
        MY,
        {
            "setup_consumers": [("x", "YES")],
            "events_statements_summary_by_digest": [
                ("shop", "SELECT ?", None, 3, 3e9, 1e9, 2e9, 3, 30, 0, 1700000000, 1700000100)
            ],
        },
    )
    out = read_heavy_queries(my, now=T0)  # type: ignore[arg-type]
    assert out["queries"][0]["digest"] is None


# --- linha de base ---------------------------------------------------------------------


def _samples(rows: list[tuple[Any, ...]]) -> None:
    db = get_database()
    with db.transaction() as conn:
        conn.executemany(
            "INSERT INTO client_samples (connection_id, sampled_at, pid, user_name, "
            "application, client_host, database_name, state, seconds, xact_seconds, query, "
            "rows_modified, rows_locked, tables_locked) "
            "VALUES (1, ?, ?, 'app', 'etl', 'h', 'd', ?, ?, 0, ?, ?, ?, ?)",
            rows,
        )


def test_baseline_groups_consecutive_samples_into_one_execution(store: TrackingStore) -> None:
    """Amostras seguidas da mesma sessão viram uma execução (maiores valores)."""
    tid, _ = make(store)

    def at(seconds: int) -> str:
        return (T0 + dt.timedelta(seconds=seconds)).isoformat(timespec="seconds")

    other = "SELECT 1 FROM unrelated"
    _samples(
        [
            (at(0), 7, "active", 30, SLOW.replace("= ?", "= 5"), None, 1_000_000, 1),
            (at(30), 7, "active", 60, SLOW.replace("= ?", "= 5"), None, 9_021_043, 2),
            (at(60), 7, "active", 90, SLOW.replace("= ?", "= 5"), None, 5_000, 1),
            (at(90), 7, "active", 5, other, None, None, None),
            # outra execução da mesma sessão: a duração voltou a zero
            (at(600), 7, "active", 4, SLOW.replace("= ?", "= 77"), None, 100, 1),
            # outra sessão
            (at(30), 8, "active", 20, SLOW.replace("= ?", "= 9"), None, 50, 1),
        ]
    )
    previous = store.versions(tid)[0]
    found = executions_from_samples(get_database(), 1, previous, gap_seconds=90)
    assert len(found) == 3
    big = max(found, key=lambda e: e["duration_ms"])
    assert big["duration_ms"] == 90_000
    assert big["rows_locked"] == 9_021_043
    assert big["tables_locked"] == 2
    assert big["origin"] == "history"
    assert big["session_pid"] == 7
    # entra e aparece no detalhe como execução gravada, no lugar do resumo importado
    store.record_executions(1, tid, found)
    detail = build_detail(
        store, store.get(tid), hours=720, engine="mysql", now=T0 + dt.timedelta(days=1)
    )  # type: ignore[arg-type]
    first = detail["versions"][0]["stats"]
    assert first["source"] == "recorded"
    assert first["rows_locked_max"] == 9_021_043
    assert first["executions"] == 3
    # de novo não repete
    assert not any(store.record_executions(1, tid, found))


# --- sessão, sugestões ----------------------------------------------------------


def heavy_item(digest: str | None, sql: str, **change: Any) -> HeavyQuery:
    base: HeavyQuery = {
        "rank": 1,
        "key": f"k-{sql[:20]}-{digest}",
        "schema": "ic_ferramentas",
        "user": None,
        "sql": sql,
        "sample_sql": None,
        "calls": 5,
        "total_ms": 500.0,
        "mean_ms": 100.0,
        "max_ms": 200.0,
        "rows": 0,
        "rows_read": 1000,
        "no_index_calls": None,
        "tables": [{"schema": "ic_ferramentas", "name": "f_CartaoICP"}],
        "truncated": False,
        "first_seen": None,
        "last_seen": None,
        "hint": None,
        "digest": digest,
    }
    base.update(change)  # type: ignore[typeddict-item]
    return base


def test_session_digest_mysql_uses_statement_digest() -> None:
    """MySQL 8.0+ pergunta o digest ao servidor."""
    s = Fake(MY, {"STATEMENT_DIGEST": [(D_SLOW,)]})
    out = session_digest(s, 7, SLOW.replace("?", "5"), [heavy_item(D_SLOW, SLOW)])  # type: ignore[arg-type]
    assert out["digest"] == D_SLOW
    assert out["source"] == "statement_digest"
    assert out["match"] is not None
    assert s.sent[0][1] == (SLOW.replace("?", "5"),)


def test_session_digest_postgres_uses_query_id_and_falls_back_to_text() -> None:
    """PostgreSQL 14+ lê query_id; antes, acha pelo texto normalizado."""
    s = Fake(PG, {"pg_stat_activity": [("-77",)]})
    out = session_digest(s, 3, "select 1", [heavy_item("-77", "SELECT $1")])  # type: ignore[arg-type]
    assert (out["digest"], out["source"]) == ("-77", "query_id")
    old = Fake(parse_postgres_version(120005))
    out = session_digest(
        old, 3, "SELECT * FROM t WHERE id = 42", [heavy_item("-9", "SELECT * FROM t WHERE id = $1")]
    )  # type: ignore[arg-type]
    assert (out["digest"], out["source"]) == ("-9", "text")
    # consulta que ainda não está na aba Consultas: texto sem valores, sem digest
    out = session_digest(old, 3, "SELECT * FROM novo WHERE c = 'x@y.com'", [])  # type: ignore[arg-type]
    assert out["digest"] is None
    assert "x@y.com" not in out["sql"]


def test_suggest_join_by_target_table(store: TrackingStore) -> None:
    """A consulta que grava na mesma tabela de um acompanhamento é oferecida."""
    tid, _ = make(store)
    newer = "INSERT INTO ic_ferramentas.f_CartaoICP SELECT * FROM other"
    got = suggest_join(
        store, 1, newer, [{"schema": "ic_ferramentas", "name": "f_CartaoICP"}], "d" * 64
    )
    assert got is not None
    assert got["tracking_id"] == tid
    assert not got["already_version"]
    again = suggest_join(store, 1, newer, [], D_FAST)
    assert again is not None
    assert again["already_version"]
    assert suggest_join(store, 1, "SELECT 1 FROM x", [{"schema": "", "name": "x"}], "z") is None


def test_previous_suggestions_put_writers_of_the_same_table_first() -> None:
    reader = heavy_item("r" * 64, "SELECT * FROM ic_ferramentas.f_CartaoICP")
    writer = heavy_item("w" * 64, "INSERT INTO ic_ferramentas.f_CartaoICP SELECT 1 FROM o")
    unrelated = heavy_item("u" * 64, "SELECT 1 FROM z", tables=[{"schema": "", "name": "z"}])
    same = heavy_item(D_FAST, FAST)
    snap_writer = heavy_item(None, "UPDATE ic_ferramentas.f_CartaoICP SET a = ?")
    out = suggest_previous(
        FAST,
        [{"schema": "ic_ferramentas", "name": "f_CartaoICP"}],
        D_FAST,
        [reader, unrelated, same, writer],
        [(4, "2026-12-01T00:00:00+00:00", [snap_writer])],
    )
    sqls = [c["query"]["sql"] for c in out]
    assert FAST not in sqls
    assert "SELECT 1 FROM z" not in sqls
    assert [c["writes_target"] for c in out] == [True, True, False]
    assert out[0]["source"] == "current"
    assert out[1]["source"] == "snapshot"
    assert out[1]["snapshot_id"] == 4


def test_text_normalization_is_value_free_and_prefix_aware() -> None:
    a = normalize("INSERT INTO `db`.`t` (a) VALUES (1, 'x', 3.5) -- c")
    assert "x" not in a.replace("insert", "")
    assert normalize("select * from t where id in (1,2,3)") == normalize(
        "SELECT * FROM t WHERE id IN (?, ?)"
    )
    long = "select " + ", ".join(f"col{i}" for i in range(80)) + " from t"
    assert same_statement(normalize(long), normalize(long[:200]), b_truncated=True)
    assert not same_statement(normalize(long), normalize(long[:200]))
    assert write_target("update only Shop.Orders set a = 1") == ("shop", "orders")
    assert write_target("SELECT 1") is None


# --- coleta ---------------------------------------------------------------------


def mysql_session(history: Any = (), summary: Any = (), *, long_on: bool = False) -> Fake:
    return Fake(
        MY,
        {
            "setup_consumers": [
                ("statements_digest", "YES"),
                ("events_statements_history", "YES"),
                ("events_statements_history_long", "YES" if long_on else "NO"),
            ],
            "global_status": [(1000.0,)],
            "events_statements_history h": history,
            "events_statements_history_long h": [],
            "GROUP BY DIGEST": summary,
        },
    )


def collector(store: TrackingStore) -> TrackingCollector:
    return TrackingCollector(1, store, discover_every=1000)


def history_row(
    event: int, ms: float, *, digest: str = D_FAST, pid: int | None = 10
) -> tuple[Any, ...]:
    # THREAD_ID, EVENT_ID, DIGEST, TIMER_END (ps desde a partida), TIMER_WAIT (ps), examinadas,
    # enviadas, afetadas, PROCESSLIST_ID
    return (55, event, digest, int(990e12 + event), int(ms * 1e9), 884_223, 0, 884_223, pid)


def test_mysql_history_rows_become_executions_without_repeating(store: TrackingStore) -> None:
    """Execuções terminadas do history, sem repetir (THREAD_ID, EVENT_ID)."""
    tid, ids = make(store)
    c = collector(store)
    s = mysql_session(
        history=[history_row(1, 5000), history_row(2, 5200)],
        summary=[(D_FAST, 2, 10.2e12, 1_768_446, 0)],
    )
    c.collect(s, T0, [])  # type: ignore[arg-type]
    c.collect(s, T0 + dt.timedelta(seconds=30), [])  # type: ignore[arg-type]  # as mesmas linhas de novo
    found, _ = store.executions(tid)
    assert len(found) == 2
    assert {e["duration_ms"] for e in found} == {5000.0, 5200.0}
    assert all(e["version_id"] == ids["v2"] and e["origin"] == "execution" for e in found)
    assert all(e["rows_read"] == 884_223 for e in found)
    assert all(e["session_pid"] == 10 for e in found)
    # outra instância (app reaberto) também não repete
    again = collector(store)
    again.collect(s, T0 + dt.timedelta(minutes=5), [])  # type: ignore[arg-type]
    assert len(store.executions(tid)[0]) == 2


def test_mysql_counter_increase_not_covered_becomes_a_batch_with_mean(store: TrackingStore) -> None:
    """O que o COUNT_STAR mostra a mais vira um lote com média e quantas soma."""
    tid, _ = make(store)
    c = collector(store)
    c.collect(mysql_session(summary=[(D_FAST, 10, 50e12, 1000, 0)]), T0, [])  # type: ignore[arg-type]
    # 6 execuções a mais; uma delas está no history (5 s), as outras 5 só nos contadores
    s = mysql_session(history=[history_row(9, 5000)], summary=[(D_FAST, 16, 80e12, 6000, 0)])
    c.collect(s, T0 + dt.timedelta(seconds=30), [])  # type: ignore[arg-type]
    found, _ = store.executions(tid)
    batch = next(e for e in found if e["origin"] == "batch")
    assert batch["batch_count"] == 5
    assert batch["duration_ms"] == pytest.approx(5000.0)  # (30 s - 5 s) / 5
    assert any(e["origin"] == "execution" for e in found)
    stats = build_detail(
        store, store.get(tid), hours=24, engine="mysql", now=T0 + dt.timedelta(hours=1)
    )["versions"][1]["stats"]  # type: ignore[arg-type]
    assert stats["executions"] == 6
    assert stats["batched"] == 5


def test_counter_reset_restarts_the_base_and_is_never_negative(store: TrackingStore) -> None:
    """Um reset dos contadores não gera número negativo."""
    tid, _ = make(store)
    c = collector(store)
    c.collect(mysql_session(summary=[(D_FAST, 100, 500e12, 1000, 0)]), T0, [])  # type: ignore[arg-type]
    c.collect(mysql_session(summary=[(D_FAST, 3, 6e12, 10, 0)]), T0 + dt.timedelta(seconds=30), [])  # type: ignore[arg-type]
    assert store.executions(tid)[0] == []
    c.collect(mysql_session(summary=[(D_FAST, 5, 10e12, 20, 0)]), T0 + dt.timedelta(seconds=60), [])  # type: ignore[arg-type]
    (batch,) = store.executions(tid)[0]
    assert batch["batch_count"] == 2
    assert batch["duration_ms"] == pytest.approx(2000.0)
    assert batch["duration_ms"] >= 0


def test_mysql_locks_come_from_the_biggest_value_seen_while_running(store: TrackingStore) -> None:
    """trx_rows_locked e trx_tables_locked, pelo maior valor visto."""
    tid, _ = make(store)
    c = collector(store)
    s1 = client(query=FAST, trx_rows_locked=100, trx_tables_locked=1, query_seconds=2)
    s2 = client(query=FAST, trx_rows_locked=884_223, trx_tables_locked=2, query_seconds=32)
    s3 = client(query=FAST, trx_rows_locked=5, trx_tables_locked=1, query_seconds=62)
    for n, sess in enumerate((s1, s2, s3)):
        c.collect(mysql_session(), T0 + dt.timedelta(seconds=30 * n), [sess])  # type: ignore[arg-type]
    # a sessão some e a execução terminada aparece no history
    c.collect(
        mysql_session(history=[history_row(1, 61000, pid=10)]), T0 + dt.timedelta(seconds=95), []
    )  # type: ignore[arg-type]
    (execution,) = store.executions(tid)[0]
    assert execution["rows_locked"] == 884_223
    assert execution["tables_locked"] == 2


def test_mysql_locks_match_by_start_when_the_connection_already_closed(
    store: TrackingStore,
) -> None:
    """Sem PROCESSLIST_ID (a conexão fechou), o pico casa pelo começo da execução.

    Visto no MySQL 8.0 real: o cliente que roda a carga desconecta e o history fica sem sessão.
    """
    tid, _ = make(store)
    c = collector(store)
    s1 = client(query=FAST, trx_rows_locked=100, trx_tables_locked=1, query_seconds=2)
    s2 = client(query=FAST, trx_rows_locked=101_227, trx_tables_locked=3, query_seconds=32)
    for n, sess in enumerate((s1, s2)):
        c.collect(mysql_session(), T0 + dt.timedelta(seconds=30 * n), [sess])  # type: ignore[arg-type]
    # terminou em T0+50 (10 s antes da leitura em T0+60) depois de 52 s: começou em T0-2 s
    c.collect(
        mysql_session(history=[history_row(1, 52000, pid=None)]), T0 + dt.timedelta(seconds=60), []
    )  # type: ignore[arg-type]
    (execution,) = store.executions(tid)[0]
    assert execution["rows_locked"] == 101_227
    assert execution["tables_locked"] == 3
    assert execution["session_pid"] == 10


def test_server_execution_completes_the_one_imported_from_session_history(
    store: TrackingStore,
) -> None:
    """A execução do histórico de sessões e a mesma contada pelo servidor viram uma.

    Visto no MySQL 8.0 real: a linha de base trazia a execução do histórico de sessões e a coleta
    gravava de novo a mesma execução lida do history, contando duas vezes.
    """
    tid, ids = make(store)
    base: dict[str, Any] = {"version_id": ids["v1"]}
    store.record_executions(
        1,
        tid,
        [
            {
                **base,
                "started_at": T0,
                "ended_at": T0 + dt.timedelta(seconds=29),
                "duration_ms": 29000,
                "rows_locked": 101_227,
                "tables_locked": 3,
                "session_pid": 16,
                "origin": "history",
                "source_key": "h:16:1",
            }
        ],
    )  # type: ignore[list-item]
    fresh = store.record_executions(
        1,
        tid,
        [
            {
                **base,
                "started_at": T0 + dt.timedelta(seconds=1),
                "ended_at": T0 + dt.timedelta(seconds=31),
                "duration_ms": 29350,
                "rows_read": 100_001_000,
                "origin": "execution",
                "source_key": "m:75:9:1",
            }
        ],
    )  # type: ignore[list-item]
    assert fresh == [True]
    (execution,) = store.executions(tid)[0]
    assert execution["origin"] == "execution"
    assert execution["duration_ms"] == 29350
    assert execution["rows_read"] == 100_001_000
    assert execution["rows_locked"] == 101_227
    assert execution["session_pid"] == 16
    # uma execução de outro horário continua separada
    store.record_executions(
        1,
        tid,
        [
            {
                **base,
                "started_at": T0 + dt.timedelta(minutes=5),
                "ended_at": T0 + dt.timedelta(minutes=5, seconds=30),
                "duration_ms": 30000,
                "origin": "execution",
                "source_key": "m:75:20:1",
            }
        ],
    )  # type: ignore[list-item]
    assert len(store.executions(tid)[0]) == 2


def test_mysql_without_history_uses_running_sessions_and_says_so(store: TrackingStore) -> None:
    tid, _ = make(store)
    c = collector(store)
    off = mysql_session()
    off.answers["setup_consumers"] = [
        ("statements_digest", "YES"),
        ("events_statements_history", "NO"),
        ("events_statements_history_long", "NO"),
    ]
    c.collect(off, T0, [client(query=FAST, query_seconds=10, trx_rows_locked=7)])  # type: ignore[arg-type]
    c.collect(off, T0 + dt.timedelta(seconds=40), [])  # type: ignore[arg-type]
    (execution,) = store.executions(tid)[0]
    assert execution["rows_locked"] == 7
    assert execution["duration_ms"] == pytest.approx(50_000)  # de 10 s antes da leitura até sumir
    assert "history_off" in c.status()["notes"]


PG_SQL = "INSERT INTO ic_ferramentas.f_cartaoicp SELECT * FROM src WHERE x = $1"


def pg_session(summary: Any = (), query_ids: Any = ()) -> Fake:
    return Fake(
        PG,
        {
            "pg_extension": [(1,)],
            "compute_query_id": [("auto",)],
            "queryid::text = ANY": lambda params: summary,
            "pg_stat_activity": query_ids,
        },
    )


def test_postgres_counter_difference_becomes_a_batch(store: TrackingStore) -> None:
    """Calls, tempo total e linhas de pg_stat_statements entre leituras."""
    tid = store.create(1, "PG", version("-5", PG_SQL))
    c = collector(store)
    c.collect(pg_session([("-5", 10, 1000.0, 50, 400)]), T0, [])  # type: ignore[arg-type]
    c.collect(pg_session([("-5", 14, 1400.0, 90, 800)]), T0 + dt.timedelta(seconds=30), [])  # type: ignore[arg-type]
    (batch,) = store.executions(tid)[0]
    assert batch["origin"] == "batch"
    assert batch["batch_count"] == 4
    assert batch["duration_ms"] == pytest.approx(100.0)
    assert batch["rows_sent"] == 10
    # reset (pg_stat_statements_reset): recomeça a base
    c.collect(pg_session([("-5", 2, 20.0, 1, 1)]), T0 + dt.timedelta(seconds=60), [])  # type: ignore[arg-type]
    assert len(store.executions(tid)[0]) == 1


def test_postgres_running_session_is_measured_when_it_disappears(store: TrackingStore) -> None:
    """Execução vista rodando, duração medida, tabelas travadas."""
    tid = store.create(1, "PG", version("-5", PG_SQL))
    c = collector(store)
    sess = client(
        query="insert into ic_ferramentas.f_cartaoicp select * from src where x = 7",
        pid=22,
        query_seconds=40,
        trx_tables_locked=2,
    )
    base = pg_session([("-5", 10, 1000.0, 50, 400)], [(22, "-5")])
    c.collect(base, T0, [sess])  # type: ignore[arg-type]
    c.collect(base, T0 + dt.timedelta(seconds=30), [{**sess, "query_seconds": 70}])  # type: ignore[arg-type]
    # ela terminou e o contador subiu 1 (a mesma execução): não vira lote
    done = pg_session([("-5", 11, 1090.0, 51, 410)])
    c.collect(done, T0 + dt.timedelta(seconds=60), [])  # type: ignore[arg-type]
    (execution,) = store.executions(tid)[0]
    assert execution["origin"] == "execution"
    assert execution["session_pid"] == 22
    assert execution["tables_locked"] == 2
    assert execution["duration_ms"] == pytest.approx(
        100_000
    )  # de 40 s antes da primeira leitura até sumir


def test_paused_tracking_collects_nothing(store: TrackingStore) -> None:
    """Só conexões com acompanhamento ativo."""
    tid, _ = make(store)
    store.set_active(tid, False)
    s = mysql_session(history=[history_row(1, 5000)])
    c = collector(store)
    c.collect(s, T0, [])  # type: ignore[arg-type]
    assert s.sent == []
    assert store.executions(tid)[0] == []


def test_sampler_runs_the_tracker_in_the_same_round_and_survives_its_errors(
    store: TrackingStore,
) -> None:
    """A coleta pega carona na rodada da amostragem."""
    calls: list[int] = []

    class Boom:
        def collect(self, session: Any, now: dt.datetime, sessions: list[ClientSession]) -> None:
            calls.append(len(sessions))
            raise RuntimeError("falhou")

        def maintain(self, *a: Any, **k: Any) -> None:
            calls.append(-1)

    my = Fake(MY, {"performance_schema.threads": []})

    def settings() -> SamplingSettings:
        return {"interval_seconds": 30, "retention_days": 7, "max_rows": 10000}

    sampler = Sampler(1, lambda: my, SampleStore(get_database()), settings, tracker=Boom())  # type: ignore[arg-type]
    sampler.sample_once()
    assert calls == [0]
    assert sampler.samples == 1  # o histórico de clientes não parou
    plain = Sampler(1, lambda: my, SampleStore(get_database()), settings)  # type: ignore[arg-type]
    plain.sample_once()
    assert plain.samples == 1


# --- versões novas e sugestões ---------------------------------------------------------


def test_text_mode_makes_a_new_digest_a_version_and_digest_mode_only_suggests(
    store: TrackingStore,
) -> None:
    text_id = store.create(
        1,
        "Por trecho",
        version(D_SLOW, SLOW),
        mode="text",
        snippet="insert into ic_ferramentas.f_CartaoICP",
    )
    digest_id = store.create(1, "Por digest", version(D_SLOW, SLOW))
    new_text = "INSERT INTO `ic_ferramentas` . `f_CartaoICP` ( `a` ) SELECT `a` FROM `src2`"
    unrelated = "UPDATE `other` SET `a` = ?"
    s = mysql_session(
        summary=lambda params: [],
    )
    s.answers["LOCATE"] = [
        ("c" * 64, "ic_ferramentas", new_text, 4, 8e12, 3e12, 5000),
        ("d" * 64, "ic_ferramentas", unrelated, 4, 8e12, 3e12, 5000),
    ]
    c = TrackingCollector(1, store, discover_every=1)
    c.collect(s, T0, [])  # type: ignore[arg-type]
    texts = store.versions(text_id)
    assert [v["digest"] for v in texts] == [D_SLOW, "c" * 64]
    assert texts[-1]["role"] == "current"
    assert store.suggestions(text_id) == []
    # modo digest: sugestão pendente, não versão
    assert [v["digest"] for v in store.versions(digest_id)] == [D_SLOW]
    (suggestion,) = store.suggestions(digest_id)
    assert suggestion["digest"] == "c" * 64
    # a mesma sugestão não volta depois de ignorada
    store.set_suggestion_status(suggestion["id"], "ignored")
    c.collect(s, T0 + dt.timedelta(seconds=30), [])  # type: ignore[arg-type]
    assert store.suggestions(digest_id) == []


# --- o que falta no servidor ----------------------------------------------------------


def test_sources_say_what_is_missing_on_each_engine() -> None:
    off = Fake(
        MY, {"setup_consumers": [("statements_digest", "NO"), ("events_statements_history", "NO")]}
    )
    status = probe_sources(off)  # type: ignore[arg-type]
    assert not status["available"]
    assert status["missing"] == ["digest_off", "history_off"]
    assert status["intervention"] == "mysql.perf.enable_statements_digest"
    denied = Fake(MY, {"setup_consumers": DbAccessError(ErrorKind.PERMISSION_DENIED, "x")})
    assert probe_sources(denied)["missing"] == ["permission_denied"]  # type: ignore[arg-type]
    no_ext = Fake(PG, {"pg_extension": []})
    out = probe_sources(no_ext)  # type: ignore[arg-type]
    assert out["missing"] == ["pgss_needs_restart"]
    assert out["howto"]
    ok = probe_sources(pg_session())  # type: ignore[arg-type]
    assert ok["available"]
    assert ok["session_digest"]


# --- comparação e exportação -----------------------------------------------------------------


def test_comparison_says_how_many_times_faster_and_warns_about_few_runs(
    store: TrackingStore,
) -> None:
    """Vezes e %, aviso com menos de 3 execuções na atual."""
    tid, ids = make(store)
    rows = [
        {
            "version_id": ids["v2"],
            "started_at": T0,
            "ended_at": T0 + dt.timedelta(seconds=5),
            "duration_ms": 5000,
            "rows_read": 884_223,
            "rows_locked": 884_223,
            "tables_locked": 1,
            "origin": "execution",
            "source_key": "a",
        }
    ]
    store.record_executions(1, tid, rows)  # type: ignore[arg-type]
    store.record_executions(
        1,
        tid,
        [
            {
                "version_id": ids["v1"],
                "started_at": T0,
                "ended_at": T0 + dt.timedelta(seconds=18),
                "duration_ms": 18435,
                "rows_read": 9_000_000,
                "rows_locked": 9_021_043,
                "tables_locked": 4,
                "origin": "history",
                "source_key": "h",
            }
        ],
    )
    detail = build_detail(
        store, store.get(tid), hours=24, engine="mysql", now=T0 + dt.timedelta(hours=1)
    )  # type: ignore[arg-type]
    cmp = detail["comparison"]
    assert cmp["available"]
    assert cmp["direction"] == "faster"
    assert cmp["ratio"] == pytest.approx(3.69, abs=0.01)
    assert cmp["duration_pct"] == pytest.approx(-72.9, abs=0.1)
    assert cmp["rows_locked_pct"] == pytest.approx(-90.2, abs=0.1)
    assert cmp["low_sample"] is True
    assert detail["rows_read_kind"] == "rows_examined"
    # a mais nova primeiro
    assert [e["origin"] for e in detail["executions"]] == ["history", "execution"]
    assert compare_versions(detail["versions"]) == cmp
    csv_text = executions_csv(detail["executions"], list(detail["versions"]))
    lines = csv_text.strip().splitlines()
    assert lines[0].startswith("started_at,ended_at,version,digest,duration_ms")
    assert len(lines) == 3


# --- guarda e tamanho do histórico ----------------------------------------------------


def test_executions_follow_retention_limit_and_clear(store: TrackingStore) -> None:
    tid, ids = make(store)
    items: list[Any] = [
        {
            "version_id": ids["v2"],
            "started_at": T0 + dt.timedelta(days=d),
            "ended_at": T0 + dt.timedelta(days=d, seconds=5),
            "duration_ms": 5000,
            "origin": "execution",
            "source_key": f"k{d}",
        }
        for d in range(10)
    ]
    store.record_executions(1, tid, items)
    now = T0 + dt.timedelta(days=10)
    assert store.purge(now, 7) == 3
    assert store.count() == 7
    assert store.enforce_limit(5) == 3  # sobra 90% de 5 (4)
    assert store.count() == 4
    assert store.clear_executions(1) == 4
    assert store.get(tid) is not None  # o acompanhamento fica
    store.record_executions(1, tid, items[:2])
    with get_database().transaction() as conn:
        conn.execute("DELETE FROM connections WHERE id = 1")
    assert store.count() == 0  # apagar a conexão apaga tudo


# --- ponte -----------------------------------------------------------------------------

FORM = {
    "name": "MY",
    "engine": "mysql",
    "host": "localhost",
    "port": 3306,
    "username": "u",
    "database": "ic_ferramentas",
}


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> BridgeApi:
    monkeypatch.setattr("dbcheckup.bridge.commands.probe", lambda params: MY)
    return BridgeApi()


def _ok(out: dict[str, Any]) -> Any:
    assert out["ok"] is True, out
    return out["result"]


def test_bridge_lifecycle(api: BridgeApi, monkeypatch: pytest.MonkeyPatch) -> None:
    """Listar, criar, renomear, pausar, versões, sugestões, detalhe, apagar."""
    cid = _ok(api.call("connections.create", {"connection": FORM, "password": "p"}))["id"]
    created = _ok(
        api.call(
            "tracking.create",
            {
                "id": cid,
                "name": "Carga",
                "query": version(D_FAST, FAST, sample_sql="select 'segredo' from t where a = 99"),
                "previous": version(
                    D_SLOW, SLOW, calls=1, mean_ms=18435.0, max_ms=18435.0, rows_read=9
                ),
            },
        )
    )
    tid = created["tracking"]["id"]
    assert created["comparison"]["previous_number"] == 1
    assert [v["role"] for v in created["versions"]] == ["previous", "current"]
    listing = _ok(api.call("tracking.list", {"id": cid}))
    assert listing["trackings"][0]["name"] == "Carga"
    assert listing["trackings"][0]["versions"] == 2
    assert listing["collecting"] is False
    dup = api.call("tracking.create", {"id": cid, "name": "Carga", "query": version(D_FAST, FAST)})
    assert dup["error"]["code"] == "invalid_params"
    bad = api.call("tracking.create", {"id": cid, "name": "x", "query": {"sql": ""}})
    assert bad["error"]["code"] == "invalid_params"
    assert (
        _ok(api.call("tracking.rename", {"id": cid, "tracking_id": tid, "name": "Nova"}))[
            "trackings"
        ][0]["name"]
        == "Nova"
    )
    assert (
        _ok(api.call("tracking.pause", {"id": cid, "tracking_id": tid}))["trackings"][0]["active"]
        is False
    )
    assert (
        _ok(api.call("tracking.resume", {"id": cid, "tracking_id": tid}))["trackings"][0]["active"]
        is True
    )
    store = TrackingStore(get_database())
    store.add_suggestion(tid, version("e" * 64, FAST + " v3"), now=T0)
    detail = _ok(api.call("tracking.detail", {"id": cid, "tracking_id": tid, "hours": 24}))
    (suggestion,) = detail["suggestions"]
    ignored = _ok(
        api.call(
            "tracking.ignore_suggestion",
            {"id": cid, "tracking_id": tid, "suggestion_id": suggestion["id"]},
        )
    )
    assert ignored["suggestions"] == []
    store.add_suggestion(tid, version("f" * 64, FAST + " v4"), now=T0)
    (second,) = store.suggestions(tid)
    accepted = _ok(
        api.call(
            "tracking.accept_suggestion",
            {"id": cid, "tracking_id": tid, "suggestion_id": second["id"]},
        )
    )
    assert [v["number"] for v in accepted["versions"]] == [1, 2, 3]
    assert accepted["versions"][-1]["digest"] == "f" * 64
    added = _ok(
        api.call(
            "tracking.add_version",
            {"id": cid, "tracking_id": tid, "query": version("g" * 64, FAST + " v5")},
        )
    )
    assert len(added["versions"]) == 4
    removed = _ok(
        api.call(
            "tracking.remove_version",
            {"id": cid, "tracking_id": tid, "version_id": added["versions"][0]["id"]},
        )
    )
    assert len(removed["versions"]) == 3
    assert (
        api.call("tracking.detail", {"id": cid, "tracking_id": tid, "hours": 5})["error"]["code"]
        == "invalid_params"
    )
    assert (
        api.call("tracking.detail", {"id": cid, "tracking_id": 999})["error"]["code"]
        == "tracking_not_found"
    )
    saved: dict[str, Any] = {}

    def fake_save(data: bytes, filename: str, chooser: Any = None) -> str:
        saved.update(data=data, filename=filename)
        return "/tmp/x.csv"

    monkeypatch.setattr("dbcheckup.bridge.commands.save_report_bytes", fake_save)
    exported = _ok(api.call("tracking.export", {"id": cid, "tracking_id": tid}))
    assert exported["path"] == "/tmp/x.csv"
    assert saved["filename"].endswith("-execucoes.csv")
    assert b"started_at" in saved["data"]
    after = _ok(api.call("tracking.delete", {"id": cid, "tracking_id": tid}))
    assert after["trackings"] == []


def test_bridge_creates_from_a_session_and_offers_to_join(
    api: BridgeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sessão -> digest; se toca a mesma tabela de um acompanhamento, sugere juntar."""
    from contextlib import contextmanager  # noqa: PLC0415

    cid = _ok(api.call("connections.create", {"connection": FORM, "password": "p"}))["id"]
    session = Fake(
        MY,
        {
            "STATEMENT_DIGEST": [(D_FAST,)],
            "setup_consumers": [("statements_digest", "YES"), ("events_statements_history", "YES")],
            "setup_consumers ": [],
            "events_statements_summary_by_digest": [
                (
                    "ic_ferramentas",
                    FAST,
                    None,
                    4,
                    8e12,
                    3e12,
                    5e12,
                    0,
                    4000,
                    0,
                    1700000000,
                    1700000100,
                    D_FAST,
                )
            ],
        },
    )

    @contextmanager
    def fake_session(_id: int, _password: str | None) -> Any:
        yield {"session": session}

    monkeypatch.setattr("dbcheckup.bridge.commands._diagnostic_session", fake_session)
    info = _ok(
        api.call("tracking.session_info", {"id": cid, "pid": 7, "query": FAST.replace("?", "1")})
    )
    assert info["digest"] == D_FAST
    assert info["digest_source"] == "statement_digest"
    assert info["join"] is None
    assert info["query"]["digest"] == D_FAST
    created = _ok(
        api.call(
            "tracking.create_from_session",
            {"id": cid, "pid": 7, "query": FAST.replace("?", "1"), "name": "Da sessão"},
        )
    )
    tid = created["tracking"]["id"]
    assert created["versions"][-1]["digest"] == D_FAST
    # outra consulta que grava na mesma tabela: oferece juntar
    other = "INSERT INTO ic_ferramentas.f_CartaoICP SELECT 1 FROM outra"
    session.answers["STATEMENT_DIGEST"] = [("9" * 64,)]
    offered = _ok(api.call("tracking.session_info", {"id": cid, "pid": 8, "query": other}))
    assert offered["join"]["tracking_id"] == tid
    assert offered["join"]["reason"] == "write_target"
    joined = _ok(
        api.call(
            "tracking.create_from_session",
            {"id": cid, "pid": 8, "query": other, "name": "ignorado", "join_tracking_id": tid},
        )
    )
    assert [v["digest"] for v in joined["versions"]] == [D_FAST, "9" * 64]
    assert len(_ok(api.call("tracking.list", {"id": cid}))["trackings"]) == 1


def test_bridge_previous_candidates_and_sources(
    api: BridgeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    from contextlib import contextmanager  # noqa: PLC0415

    cid = _ok(api.call("connections.create", {"connection": FORM, "password": "p"}))["id"]
    session = Fake(
        MY,
        {
            "setup_consumers": [("statements_digest", "YES"), ("events_statements_history", "NO")],
            "events_statements_summary_by_digest": [
                (
                    "ic_ferramentas",
                    SLOW,
                    None,
                    4,
                    8e12,
                    3e12,
                    5e12,
                    0,
                    4000,
                    0,
                    1700000000,
                    1700000100,
                    D_SLOW,
                )
            ],
        },
    )

    @contextmanager
    def fake_session(_id: int, _password: str | None) -> Any:
        yield {"session": session}

    monkeypatch.setattr("dbcheckup.bridge.commands._diagnostic_session", fake_session)
    out = _ok(api.call("tracking.previous_candidates", {"id": cid, "sql": FAST}))
    assert [c["query"]["digest"] for c in out["candidates"]] == [D_SLOW]
    assert out["candidates"][0]["writes_target"] is True
    sources = _ok(api.call("tracking.sources", {"id": cid}))
    assert sources["available"] is True
    assert sources["missing"] == ["history_off"]


def test_history_clear_also_clears_tracking_executions(api: BridgeApi) -> None:
    """Apagar o histórico da conexão apaga as execuções (o acompanhamento fica)."""
    cid = _ok(api.call("connections.create", {"connection": FORM, "password": "p"}))["id"]
    store = TrackingStore(get_database())
    tid = store.create(cid, "A", version(D_FAST, FAST))
    (v,) = store.versions(tid)
    store.record_executions(
        cid,
        tid,
        [
            {
                "version_id": v["id"],
                "started_at": T0,
                "ended_at": T0,
                "duration_ms": 1,
                "source_key": "a",
            }
        ],
    )
    result = _ok(api.call("history.clear", {"connection_id": cid}))
    assert result["deleted"] == 1
    assert store.count(cid) == 0
    assert store.get(tid) is not None
    maintained = _ok(api.call("history.compact", {}))
    assert maintained["vacuumed"] is True
