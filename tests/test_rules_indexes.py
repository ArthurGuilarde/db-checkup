"""Novas regras de índices com sessão simulada.

regras nos dois bancos (quando a versão suporta). A chave estrangeira sem índice já
existe no PostgreSQL (`postgresql.indexes.fk_without_index`); no MySQL não se aplica, porque o
InnoDB cria sozinho o índice que a chave estrangeira exige.
limites parametrizáveis com padrão, textos pt/en e SQL sugerido.
a regra é da área `indexes` (coluna Problemas e Inspeção) e o achado traz as colunas
que a interface usa para ligá-lo ao índice ou à tabela.
cada regra roda numa sessão simulada.
"""

from __future__ import annotations

from typing import Any

import pytest

from dbcheckup.dbaccess import QueryResult, parse_mysql_version, parse_postgres_version
from dbcheckup.diagnostics import run_rules
from dbcheckup.rules.package import builtin_dir, read_package_dir
from test_diagnostics import FakeSession, builtin_rule

NEW_RULES = [
    "postgresql.indexes.low_cardinality",
    "postgresql.indexes.too_many_per_table",
    "mysql.indexes.low_cardinality",
    "mysql.indexes.too_many_per_table",
    "mysql.indexes.invisible",
]


def _run(
    rule_id: str,
    columns: list[str],
    rows: list[tuple[Any, ...]],
    *,
    limits: dict[str, float] | None = None,
    language: str = "pt",
) -> dict[str, Any]:
    rule = builtin_rule(rule_id)
    version = (
        parse_postgres_version(170012)
        if rule["engine"] == "postgresql"
        else parse_mysql_version("8.4.3")
    )
    session = FakeSession({rule["query"]["sql"]: QueryResult(columns, rows)}, version=version)
    result: dict[str, Any] = dict(run_rules(session, [rule], language=language, limits=limits))
    assert result["errors"] == []
    return result


@pytest.mark.parametrize("rule_id", NEW_RULES)
def test_rule_shape(rule_id: str) -> None:
    rule = builtin_rule(rule_id)
    assert rule["area"] == "indexes"  # aparece em Problemas e na Inspeção
    for field in ("title", "explanation", "suggestion"):
        assert rule[field]["pt"]
        assert rule[field]["en"]
    assert rule["suggested_sql"]["sql"]
    assert rule["suggested_sql"]["kind"] in ("read", "intervention")
    # limite ajustável com padrão (o índice invisível não tem limite: é sim ou não)
    if rule_id != "mysql.indexes.invisible":
        assert rule["params"]
    assert all("default" in p for p in rule.get("params", []))
    # a interface liga o achado ao índice (index_name + table_name) ou à tabela (table_name)
    cols = rule["query"]["columns"]
    assert "table_name" in cols
    if not rule_id.endswith("too_many_per_table"):
        assert "index_name" in cols


def test_versions_and_engines() -> None:
    assert builtin_rule("postgresql.indexes.low_cardinality")["versions"] == {
        "min": "15",
        "max": "19",
    }
    for rule_id in NEW_RULES:
        if rule_id.startswith("mysql"):
            assert builtin_rule(rule_id)["versions"] == {"min": "8.0", "max": "26.10"}
    # chave estrangeira sem índice: já existe no PostgreSQL; no MySQL o InnoDB cria o índice
    ids = {r["id"] for r in read_package_dir(builtin_dir())["rules"]}
    assert "postgresql.indexes.fk_without_index" in ids
    assert "mysql.indexes.fk_without_index" not in ids


def test_shared_params_are_identical_across_engines() -> None:
    for first, second in (
        ("postgresql.indexes.low_cardinality", "mysql.indexes.low_cardinality"),
        ("postgresql.indexes.too_many_per_table", "mysql.indexes.too_many_per_table"),
    ):
        assert builtin_rule(first)["params"] == builtin_rule(second)["params"]


PG_LOW = ["table_schema", "table_name", "index_name", "column_name", "estimated_rows",
          "distinct_values", "index_size"]  # fmt: skip


def test_postgres_low_cardinality() -> None:
    rows: list[tuple[Any, ...]] = [
        ("public", "orders", "idx_orders_status", "status", 50000, 4, "1 MB"),
        ("public", "orders", "idx_orders_city", "city", 50000, 300, "1 MB"),  # distinto demais
        ("public", "small", "idx_small_flag", "flag", 200, 2, "8 kB"),  # tabela pequena
    ]
    result = _run("postgresql.indexes.low_cardinality", PG_LOW, rows)
    assert [f["object"] for f in result["findings"]] == ["public.idx_orders_status"]
    finding = result["findings"][0]
    assert finding["severity"] == "info"
    assert finding["values"]["index_name"] == "idx_orders_status"
    assert finding["values"]["table_name"] == "orders"
    assert finding["suggested_sql"] == 'DROP INDEX CONCURRENTLY "public"."idx_orders_status";'
    assert finding["suggested_sql_kind"] == "intervention"
    assert finding["limits"]["low_cardinality_max_distinct"] == 10


def test_low_cardinality_limits_are_adjustable() -> None:
    rows: list[tuple[Any, ...]] = [("public", "orders", "idx_city", "city", 50000, 300, "1 MB")]
    assert _run("postgresql.indexes.low_cardinality", PG_LOW, rows)["findings"] == []
    loose = _run(
        "postgresql.indexes.low_cardinality",
        PG_LOW,
        rows,
        limits={"low_cardinality_max_distinct": 500},
    )
    assert len(loose["findings"]) == 1
    assert loose["findings"][0]["limits"]["low_cardinality_max_distinct"] == 500


def test_low_cardinality_texts_pt_and_en() -> None:
    rows: list[tuple[Any, ...]] = [
        ("public", "orders", "idx_orders_status", "status", 50000, 4, "1 MB")
    ]
    pt = _run("postgresql.indexes.low_cardinality", PG_LOW, rows, language="pt")["findings"][0]
    en = _run("postgresql.indexes.low_cardinality", PG_LOW, rows, language="en")["findings"][0]
    assert "valores diferentes" in pt["explanation"]
    assert "different values" in en["explanation"]
    assert pt["technical_term"] == en["technical_term"] == "n_distinct"


def test_mysql_low_cardinality() -> None:
    columns = ["index_schema", "table_name", "index_name", "column_name", "distinct_values",
               "estimated_rows"]  # fmt: skip
    rows: list[tuple[Any, ...]] = [
        ("shop", "orders", "idx_status", "status", 3, 90000),
        ("shop", "orders", "idx_other", "other", 5000, 90000),
        ("shop", "tiny", "idx_flag", "flag", 2, 50),
    ]
    result = _run("mysql.indexes.low_cardinality", columns, rows)
    assert [f["object"] for f in result["findings"]] == ["shop.idx_status"]
    finding = result["findings"][0]
    assert (
        finding["suggested_sql"]
        == "ALTER TABLE `shop`.`orders` ALTER INDEX `idx_status` INVISIBLE;"
    )
    assert finding["values"]["index_name"] == "idx_status"


def test_mysql_invisible_index() -> None:
    columns = ["index_schema", "table_name", "index_name", "index_columns"]
    rows: list[tuple[Any, ...]] = [("shop", "orders", "idx_test", "status, created_at")]
    result = _run("mysql.indexes.invisible", columns, rows, language="en")
    assert [f["object"] for f in result["findings"]] == ["shop.idx_test"]
    finding = result["findings"][0]
    assert "invisible" in finding["explanation"]
    assert finding["suggested_sql"] == "ALTER TABLE `shop`.`orders` ALTER INDEX `idx_test` VISIBLE;"
    assert finding["suggested_sql_kind"] == "intervention"


TOO_MANY = ["table_schema", "table_name", "index_count", "estimated_rows", "indexes_size"]


@pytest.mark.parametrize("engine", ["postgresql", "mysql"])
def test_too_many_indexes_per_table(engine: str) -> None:
    rows: list[tuple[Any, ...]] = [
        ("app", "events", 14, 1_000_000, "300 MB"),
        ("app", "users", 10, 5_000, "2 MB"),  # no limite (padrão 10): não avisa
        ("app", "tags", 3, 100, "1 MB"),
    ]
    result = _run(f"{engine}.indexes.too_many_per_table", TOO_MANY, rows)
    assert [f["object"] for f in result["findings"]] == ["app.events"]
    finding = result["findings"][0]
    assert finding["values"]["table_name"] == "events"
    assert "index_name" not in finding["values"]  # achado de tabela
    assert finding["limits"]["max_indexes_per_table"] == 10
    assert finding["suggested_sql"]


@pytest.mark.parametrize("engine", ["postgresql", "mysql"])
def test_too_many_limit_is_adjustable(engine: str) -> None:
    rows: list[tuple[Any, ...]] = [("app", "users", 10, 5_000, "2 MB")]
    result = _run(
        f"{engine}.indexes.too_many_per_table", TOO_MANY, rows, limits={"max_indexes_per_table": 5}
    )
    assert [f["object"] for f in result["findings"]] == ["app.users"]
