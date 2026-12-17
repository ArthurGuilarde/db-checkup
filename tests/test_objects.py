"""Objetos por usuário: leitor de tabelas, PostgreSQL e MySQL com sessão simulada."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from dbcheckup.dbaccess import (
    DbAccessError,
    ErrorKind,
    QueryResult,
    ServerVersion,
    parse_mysql_version,
    parse_postgres_version,
)
from dbcheckup.server import NotReadOnlyError, extract_tables, read_objects

NOW = dt.datetime(2026, 12, 16, 12, 0, tzinfo=dt.UTC)


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("SELECT * FROM orders", [("", "orders")]),
        (
            "select * from shop.orders o join public.customers c on c.id = o.cid",
            [("shop", "orders"), ("public", "customers")],
        ),
        ("SELECT 1 FROM a, b AS x, c y WHERE 1=1", [("", "a"), ("", "b"), ("", "c")]),
        ('SELECT * FROM "Mixed Case"."My Table"', [("Mixed Case", "My Table")]),
        ("SELECT * FROM `shop`.`order items` LIMIT 1", [("shop", "order items")]),
        (
            "SELECT * FROM (SELECT id FROM inner_t) s JOIN other ON true",
            [("", "inner_t"), ("", "other")],
        ),
        (
            "WITH recent AS (SELECT * FROM orders) SELECT * FROM recent JOIN users USING (id)",
            [("", "orders"), ("", "users")],
        ),
        ("INSERT INTO audit_log (a) VALUES ($1)", [("", "audit_log")]),
        ("UPDATE shop.stock SET qty = qty - 1 WHERE id = $1", [("shop", "stock")]),
        ("SELECT * FROM generate_series(1, 10)", []),
        ("SELECT 'from fake_table' AS x, \"c\" FROM real_t -- from comment_t", [("", "real_t")]),
        ("/* from hidden */ SELECT * FROM t1 /* join t2 */", [("", "t1")]),
        ("DELETE FROM ONLY big_t WHERE id = 1", [("", "big_t")]),
        ("CREATE TABLE IF NOT EXISTS tmp_x (id int)", [("", "tmp_x")]),
        ("SELECT now()", []),
        ("SELECT $$from nope$$, 1 FROM yes_t", [("", "yes_t")]),
        ("", []),
    ],
)
def test_extract_tables(sql: str, expected: list[tuple[str, str]]) -> None:
    """JOIN, subconsulta, CTE, aspas, comentários e literais."""
    assert extract_tables(sql) == expected


class ScriptedSession:
    def __init__(
        self,
        answers: dict[str, list[tuple[Any, ...]] | Exception],
        *,
        version: ServerVersion,
        read_only: bool = True,
    ) -> None:
        self.answers = answers
        self._version = version
        self._read_only = read_only

    @property
    def server_version(self) -> ServerVersion:
        return self._version

    @property
    def read_only(self) -> bool:
        return self._read_only

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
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


def pg(**change: list[tuple[Any, ...]] | Exception) -> ScriptedSession:
    answers: dict[str, list[tuple[Any, ...]] | Exception] = {
        "pg_extension": [(1,)],
        "FROM pg_stat_statements s": [
            ("app", "shop", "SELECT * FROM orders o JOIN customers c ON c.id = o.cid", 30),
            ("app", "shop", "UPDATE orders SET x = $1", 20),
            ("app", "audit", "INSERT INTO log_t VALUES ($1)", 5),
            ("report", "shop", "SELECT count(*) FROM public.orders", 7),
        ],
        "pg_stat_statements_info": [(NOW - dt.timedelta(days=30),)],
    }
    answers.update(change)
    return ScriptedSession(answers, version=parse_postgres_version(170012))


def test_postgres_databases_exact_and_tables_approximate() -> None:
    result = read_objects(pg(), NOW)  # type: ignore[arg-type]
    assert result["available"]
    users = {u["user"]: u["objects"] for u in result["users"]}
    app = {(o["kind"], o["name"]): o for o in users["app"]}
    assert app[("database", "shop")]["count"] == 50
    assert app[("database", "shop")]["source"] == "exact"
    assert app[("database", "audit")]["count"] == 5
    assert app[("table", "orders")]["count"] == 50
    assert app[("table", "orders")]["source"] == "approximate"
    assert app[("table", "customers")]["count"] == 30
    assert app[("table", "orders")]["since"] == (NOW - dt.timedelta(days=30)).isoformat()
    assert app[("table", "orders")]["until"] == NOW.isoformat()
    assert ("table", "orders") in {(o["kind"], o["name"]) for o in users["report"]}
    # os mais usados primeiro
    assert [o["count"] for o in users["app"]] == sorted(
        (o["count"] for o in users["app"]), reverse=True
    )


def test_postgres_without_extension_explains_and_does_not_invent() -> None:
    result = read_objects(pg(pg_extension=[]), NOW)  # type: ignore[arg-type]
    assert not result["available"]
    assert result["reason"] == "pgss_missing"
    assert "pg_stat_statements" in (result["howto"] or "")
    assert result["users"] == []


def test_postgres_permission_denied_on_statements() -> None:
    session = pg(**{"FROM pg_stat_statements s": DbAccessError(ErrorKind.PERMISSION_DENIED, "x")})
    assert read_objects(session, NOW)["reason"] == "pgss_unreadable"  # type: ignore[arg-type]


def mysql(
    *,
    consumer: str | None = "YES",
    change: dict[str, list[tuple[Any, ...]] | Exception] | None = None,
) -> ScriptedSession:
    first = int((NOW - dt.timedelta(days=20)).timestamp())
    answers: dict[str, list[tuple[Any, ...]] | Exception] = {
        "events_statements_summary_by_digest": [
            ("shop", "SELECT * FROM `orders` WHERE `id` = ?", 100, first, first + 10),
            ("billing", "UPDATE `invoices` SET `x` = ?", 40, first, first + 10),
        ],
        "setup_consumers": [(consumer,)] if consumer is not None else [],
        "events_statements_history_long": [
            ("app", "shop", "SELECT * FROM orders o JOIN items i ON i.o = o.id", 5 * 10**12),
            ("app", "shop", "SELECT 1 FROM orders", 6 * 10**12),
            ("batch", "billing", "UPDATE invoices SET paid = 1", 7 * 10**12),
        ],
        "global_status": [(int(NOW.timestamp()), 86400)],
    }
    answers.update(change or {})
    return ScriptedSession(answers, version=parse_mysql_version("8.4.13"))


def test_mysql_digest_is_shared_and_history_gives_users() -> None:
    """O digest não tem usuário; o histórico longo tem, aproximado."""
    result = read_objects(mysql(), NOW)  # type: ignore[arg-type]
    shared = {(o["kind"], o["name"]): o for o in result["shared"]}
    assert shared[("schema", "shop")]["count"] == 100
    assert shared[("schema", "shop")]["source"] == "exact"
    assert shared[("table", "orders")]["source"] == "approximate"
    users = {u["user"]: {(o["kind"], o["name"]): o for o in u["objects"]} for u in result["users"]}
    assert users["app"][("schema", "shop")]["count"] == 2
    assert users["app"][("schema", "shop")]["source"] == "approximate"
    assert users["app"][("table", "orders")]["count"] == 2
    assert users["batch"][("table", "invoices")]["count"] == 1
    assert result["sampled"] is True
    assert result["reason"] is None
    assert result["sources"] == [
        "events_statements_summary_by_digest",
        "events_statements_history_long",
    ]


def test_mysql_consumer_off_says_how_to_turn_on() -> None:
    result = read_objects(mysql(consumer="NO"), NOW)  # type: ignore[arg-type]
    assert result["available"]
    assert result["reason"] == "consumer_off"
    assert "events_statements_history_long" in (result["howto"] or "")
    assert result["users"] == []
    assert result["shared"]  # o digest segue valendo, só sem usuário


def test_mysql_without_performance_schema_is_unavailable() -> None:
    denied = mysql(
        change={
            "events_statements_summary_by_digest": DbAccessError(ErrorKind.PERMISSION_DENIED, "x")
        }
    )
    assert read_objects(denied, NOW)["reason"] == "permission_denied"  # type: ignore[arg-type]
    missing = mysql(
        change={"events_statements_summary_by_digest": DbAccessError(ErrorKind.QUERY_FAILED, "x")}
    )
    assert read_objects(missing, NOW)["reason"] == "not_available"  # type: ignore[arg-type]


def test_needs_read_only_session() -> None:
    session = pg()
    session._read_only = False
    with pytest.raises(NotReadOnlyError):
        read_objects(session, NOW)  # type: ignore[arg-type]
