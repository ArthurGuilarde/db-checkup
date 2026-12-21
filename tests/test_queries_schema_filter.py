"""Filtro de banco/schema inteiro na aba Consultas: MySQL e PostgreSQL simulados."""

from __future__ import annotations

from typing import Any, cast

from dbcheckup.queries import compare, live_point, parse_schema_filter
from test_queries import MY_ROWS, NOW, PG_ROWS, my, pg, read
from test_query_snapshots import T1, read_all, store

#: MySQL: uma consulta sem banco padrão (coluna Banco / schema vazia) que cita `sql_dev`.`contas`
MY_OTHER: list[tuple[Any, ...]] = [
    (
        "sql_dev",
        "SELECT * FROM `contas` WHERE `id` = ?",
        None,
        7,
        9_000_000_000_000,
        10**9,
        10**9,
        7,
        7,
        0,
        1_765_000_000,
        1_765_800_000,
    ),
    (
        None,
        "DELETE FROM `sql_dev` . `contas` WHERE `id` = ?",
        None,
        3,
        8_000_000_000_000,
        10**9,
        10**9,
        3,
        3,
        0,
        1_765_000_000,
        1_765_800_000,
    ),
]


def test_parse_schema_filter() -> None:
    assert parse_schema_filter(None) is None
    assert parse_schema_filter("  ") is None
    assert parse_schema_filter("sql_devnegocios") == "sql_devnegocios"
    assert parse_schema_filter(" `shop` ") == "shop"
    assert parse_schema_filter("shop.") == "shop"
    assert parse_schema_filter("shop.*") == "shop"


def test_mysql_schema_filter_by_column_and_by_qualified_table() -> None:
    session = my(
        **{"FROM performance_schema.events_statements_summary_by_digest": MY_ROWS + MY_OTHER}
    )
    result = read(session, schema="SQL_DEV")
    assert result["schema"] == "SQL_DEV"
    assert [q["calls"] for q in result["queries"]] == [7, 3]
    assert result["matched"] == 2
    assert result["candidates"] == len(MY_ROWS) + 2
    shop = read(session, schema="shop")
    assert {q["calls"] for q in shop["queries"]} == {100, 5000}
    assert all(q["schema"] == "shop" for q in shop["queries"])


def test_mysql_schema_filter_combines_with_table_and_limit_after_filter() -> None:
    session = my(
        **{"FROM performance_schema.events_statements_summary_by_digest": MY_ROWS + MY_OTHER}
    )
    one = read(session, schema="sql_dev", limit=1)
    assert one["matched"] == 2
    assert [q["calls"] for q in one["queries"]] == [7]
    assert one["queries"][0]["rank"] == 1
    both = read(session, schema="shop", table="stock")
    assert [q["calls"] for q in both["queries"]] == [5000]
    none = read(session, schema="sql_dev", table="stock")
    assert none["queries"] == []


def test_schemas_list_for_the_selector() -> None:
    session = my(
        **{"FROM performance_schema.events_statements_summary_by_digest": MY_ROWS + MY_OTHER}
    )
    result = read(session, schema="shop")
    # a lista vem de todas as consultas lidas, não só das filtradas; sistema fica fora
    assert result["schemas"] == ["shop", "sql_dev"]
    with_system = read(session, include_system=True)
    assert "sys" in with_system["schemas"]
    assert read(session)["schema"] is None


def test_postgres_schema_filter_by_database_and_table_schema() -> None:
    rows = [*PG_ROWS, ("app", "erp", "SELECT * FROM fin.notas", 4, 100.0, 25.0, 30.0, 4, 8)]
    by_database = read(pg(**{"FROM pg_stat_statements s": rows}), schema="erp")
    assert [q["calls"] for q in by_database["queries"]] == [4]
    by_namespace = read(pg(**{"FROM pg_stat_statements s": rows}), schema="public")
    assert [q["calls"] for q in by_namespace["queries"]] == [90000]
    assert by_namespace["schemas"] == ["erp", "fin", "public", "shop"]


def test_compare_filters_by_schema() -> None:
    snaps = store()
    first = snaps.save(read_all(PG_ROWS), T1)
    live_rows = [
        (
            "app",
            "shop",
            "SELECT * FROM orders o JOIN customers c ON c.id = o.cid",
            12,
            7000.0,
            0.0,
            0.0,
            0,
            9100,
        ),
        ("app", "erp", "SELECT * FROM fin.notas", 9, 300.0, 0.0, 0.0, 0, 10),
    ]
    live = live_point(read_all(live_rows), NOW)
    before = cast("Any", snaps.load(first["id"]))
    result = compare("postgresql", before, live, to_now=True, schema="erp")
    assert result["schema"] == "erp"
    assert [q["calls"] for q in result["queries"]] == [9]
    assert result["schemas"] == ["erp", "fin", "shop"]
    everything = compare("postgresql", before, live, to_now=True)
    assert everything["schema"] is None
    assert len(everything["queries"]) == 2
