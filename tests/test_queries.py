"""Consultas mais pesadas: PostgreSQL e MySQL com sessão simulada."""

from __future__ import annotations

import datetime as dt
from typing import Any, cast

import pytest

from dbcheckup.dbaccess import (
    DbAccessError,
    ErrorKind,
    QueryResult,
    ServerVersion,
    parse_mysql_version,
    parse_postgres_version,
)
from dbcheckup.interventions import get_intervention
from dbcheckup.queries import MAX_LIMIT, parse_table_filter, read_heavy_queries
from dbcheckup.server import NotReadOnlyError

NOW = dt.datetime(2026, 12, 16, 12, 0, tzinfo=dt.UTC)
RESET = NOW - dt.timedelta(days=10)


class Scripted:
    """Responde pelo primeiro trecho de `answers` que aparecer no SQL; guarda o que recebeu."""

    def __init__(
        self,
        answers: dict[str, list[tuple[Any, ...]] | Exception],
        version: ServerVersion,
        read_only: bool = True,
    ) -> None:
        self.answers, self._version, self._read_only = answers, version, read_only
        self.sent: list[str] = []

    @property
    def server_version(self) -> ServerVersion:
        return self._version

    @property
    def read_only(self) -> bool:
        return self._read_only

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        self.sent.append(sql)
        for key, answer in self.answers.items():
            if key in sql:
                if isinstance(answer, Exception):
                    raise answer
                return answer
        raise DbAccessError(ErrorKind.QUERY_FAILED, f"sem resposta para: {sql[:60]}")

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
        return QueryResult([], self.fetch_all(sql, params))

    def close(self) -> None:
        pass


def read(session: Scripted, **kw: Any) -> Any:
    return read_heavy_queries(cast("Any", session), now=NOW, **kw)


# role, banco, texto, calls, total_ms, mean_ms, max_ms, linhas devolvidas, blocos
PG_ROWS: list[tuple[Any, ...]] = [
    (
        "app",
        "shop",
        "SELECT * FROM orders o JOIN customers c ON c.id = o.cid",
        10,
        5000.0,
        500.0,
        900.0,
        40,
        9000,
    ),
    (
        "app",
        "shop",
        "UPDATE public.stock SET qty = qty - $1 WHERE id = $2",
        90000,
        1800.5,
        0.02,
        3.0,
        90000,
        400000,
    ),
    ("report", "shop", "SELECT count(*) FROM orders", 3, 2400.0, 800.0, 1000.0, 3, 700),
    ("app", "shop", "SELECT * FROM pg_stat_statements", 50, 99999.0, 1999.98, 2000.0, 5000, 10),
    ("other", "shop", "<insufficient privilege>", 7, 800.0, 114.0, 200.0, 7, 70),
]


def pg(**change: Any) -> Scripted:
    version = change.pop("version", 170012)
    answers: dict[str, list[tuple[Any, ...]] | Exception] = {
        "pg_extension": [(1,)],
        "FROM pg_stat_statements s": PG_ROWS,
        "pg_stat_statements_info": [(RESET,)],
    }
    answers.update(change)
    return Scripted(answers, parse_postgres_version(version))


def test_postgres_top_by_total_time_hides_system_and_sets_period() -> None:
    result = read(pg())
    assert result["available"]
    assert result["accumulated"]
    assert result["since"] == RESET.isoformat()
    assert result["until"] == NOW.isoformat()
    sqls = [q["sql"] for q in result["queries"]]
    assert not any("pg_stat_statements" in s for s in sqls)  # catálogo fora por padrão
    assert result["hidden"] == 1
    assert result["candidates"] == 5
    first = result["queries"][0]
    assert first["rank"] == 1
    assert first["calls"] == 10
    assert first["total_ms"] == 5000.0
    assert first["user"] == "app"
    assert first["schema"] == "shop"
    assert first["sql"].startswith("SELECT * FROM orders")  # SQL completo, sem cortar
    assert {t["name"] for t in first["tables"]} == {"orders", "customers"}


def test_postgres_include_system_brings_catalog_queries_back() -> None:
    result = read(pg(), include_system=True)
    assert any("pg_stat_statements" in q["sql"] for q in result["queries"])


@pytest.mark.parametrize(
    ("sort", "needle"),
    [
        ("total_time", "s.total_exec_time DESC"),
        ("mean_time", "s.mean_exec_time DESC"),
        ("calls", "s.calls DESC"),
        ("rows_read", "(s.shared_blks_hit + s.shared_blks_read) DESC"),
    ],
)
def test_postgres_sort_is_done_by_the_server(sort: str, needle: str) -> None:
    session = pg()
    read(session, sort=sort)
    assert any(needle in sql and "ORDER BY" in sql for sql in session.sent)


def test_postgres_before_13_uses_old_column_names() -> None:
    session = pg(version=120005)
    read(session)
    statement = next(s for s in session.sent if "FROM pg_stat_statements s" in s)
    assert "s.total_time" in statement
    assert "exec_time" not in statement


def test_table_filter_applies_before_the_cut() -> None:
    result = read(pg(), table="customers")
    assert [q["calls"] for q in result["queries"]] == [10]
    assert result["matched"] == 1
    assert result["candidates"] == 5
    both = read(pg(), table="ORDERS", limit=1)
    assert both["matched"] == 2
    assert len(both["queries"]) == 1
    qualified = read(pg(), table="public.stock")
    assert [q["calls"] for q in qualified["queries"]] == [90000]
    wrong_schema = read(pg(), table="other.stock")
    assert wrong_schema["queries"] == []


def test_limit_is_clamped() -> None:
    assert read(pg(), limit=0)["limit"] == 1
    assert read(pg(), limit=9999)["limit"] == MAX_LIMIT


def test_parse_table_filter() -> None:
    assert parse_table_filter(" shop.orders ") == ("shop", "orders")
    assert parse_table_filter("`shop`.`orders`") == ("shop", "orders")
    assert parse_table_filter("orders") == ("", "orders")
    assert parse_table_filter("  ") is None
    assert parse_table_filter(None) is None


def test_postgres_without_extension_offers_create_when_preloaded() -> None:
    result = read(pg(pg_extension=[], **{"shared_preload_libraries": [(1,)]}))
    assert not result["available"]
    assert result["queries"] == []
    assert result["reason"] == "pgss_missing"
    assert result["intervention"] == "postgresql.pgss.create_extension"
    assert get_intervention(result["intervention"]).engine == "postgresql"


def test_postgres_without_library_explains_restart_and_offers_nothing() -> None:
    result = read(pg(pg_extension=[], **{"shared_preload_libraries": []}))
    assert result["reason"] == "pgss_needs_restart"
    assert result["intervention"] is None
    assert "shared_preload_libraries" in (result["howto"] or "")


def test_postgres_unreadable_statements() -> None:
    err = DbAccessError(ErrorKind.PERMISSION_DENIED, "x")
    result = read(pg(**{"FROM pg_stat_statements s": err}))
    assert result["reason"] == "pgss_unreadable"
    assert not result["available"]


def test_requires_read_only_session() -> None:
    session = Scripted({}, parse_postgres_version(170000), read_only=False)
    with pytest.raises(NotReadOnlyError):
        read(session)
    with pytest.raises(ValueError, match="ordenação"):
        read(pg(), sort="nope")


# schema, digest, exemplo, calls, soma, média, máx (ps), enviadas, examinadas, sem índice, datas
MY_ROWS: list[tuple[Any, ...]] = [
    (
        "shop",
        "SELECT * FROM `orders` WHERE `status` = ?",
        "SELECT * FROM orders WHERE status = 'x'",
        100,
        4_000_000_000_000,
        40_000_000_000,
        90_000_000_000,
        500,
        900000,
        100,
        1_765_000_000,
        1_765_800_000,
    ),
    (
        "shop",
        "UPDATE `shop` . `stock` SET `qty` = `qty` - ? WHERE `id` = ?",
        None,
        5000,
        700_000_000_000,
        140_000_000,
        900_000_000,
        5000,
        5000,
        0,
        1_765_100_000,
        1_765_900_000,
    ),
    (
        "sys",
        "SELECT * FROM `sys` . `statement_analysis`",
        None,
        1,
        10**9,
        10**9,
        10**9,
        1,
        1,
        0,
        1_765_200_000,
        1_765_200_001,
    ),
    (None, "SHOW TABLES", None, 40, 10**9, 10**7, 10**8, 40, 40, 0, 1_764_900_000, 1_765_900_000),
]


DIGEST = "FROM performance_schema.events_statements_summary_by_digest"


def my(**change: Any) -> Scripted:
    answers: dict[str, list[tuple[Any, ...]] | Exception] = {
        DIGEST: MY_ROWS,
        "setup_consumers": [("YES",)],
    }
    answers.update(change)
    return Scripted(answers, parse_mysql_version("8.4.3"))


def test_mysql_top_converts_picoseconds_and_keeps_sample() -> None:
    result = read(my())
    assert result["available"]
    assert result["reason"] is None
    assert result["rows_read_kind"] == "rows_examined"
    first = result["queries"][0]
    assert first["total_ms"] == 4000.0
    assert first["mean_ms"] == 40.0
    assert first["max_ms"] == 90.0
    assert first["rows_read"] == 900000
    assert first["no_index_calls"] == 100
    assert first["sample_sql"] == "SELECT * FROM orders WHERE status = 'x'"
    assert first["schema"] == "shop"
    assert first["user"] is None
    assert result["since"] is not None
    assert result["since"] < result["until"]
    assert all(q["schema"] != "sys" for q in result["queries"])  # sistema fora
    assert any(q["sql"] == "SHOW TABLES" for q in result["queries"])  # schema vazio fica


def test_mysql_table_filter_reads_digest_text() -> None:
    result = read(my(), table="shop.stock")
    assert [q["calls"] for q in result["queries"]] == [5000]


def test_mysql_marks_truncated_digest() -> None:
    long_row = (
        "shop",
        "SELECT " + "`a`, " * 300 + "`z` FROM `orders`",
        None,
        1,
        1,
        1,
        1,
        1,
        1,
        0,
        None,
        None,
    )
    result = read(my(**{DIGEST: [long_row]}))
    assert result["queries"][0]["truncated"] is True


def test_mysql_digest_off_without_rows_offers_intervention() -> None:
    result = read(
        my(**{DIGEST: [], "setup_consumers": [("NO",)]}),
    )
    assert not result["available"]
    assert result["reason"] == "digest_off"
    assert result["intervention"] == "mysql.perf.enable_statements_digest"
    assert get_intervention(result["intervention"]).engine == "mysql"


def test_mysql_digest_off_with_old_rows_still_shows_them() -> None:
    result = read(my(**{"setup_consumers": [("NO",)]}))
    assert result["available"]
    assert result["reason"] == "digest_off"
    assert result["queries"]


def test_mysql_permission_and_missing_performance_schema() -> None:
    denied = DbAccessError(ErrorKind.PERMISSION_DENIED, "x")
    gone = DbAccessError(ErrorKind.QUERY_FAILED, "x")
    key = DIGEST
    assert read(my(**{key: denied}))["reason"] == "permission_denied"
    assert read(my(**{key: gone}))["reason"] == "not_available"


def test_interventions_are_confirmed_ones_with_exact_command() -> None:
    assert "statements_digest" in get_intervention("mysql.perf.enable_statements_digest").sql
    assert "pg_stat_statements" in get_intervention("postgresql.pgss.create_extension").sql
