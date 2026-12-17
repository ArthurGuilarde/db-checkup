"""Apagar índice, ANALYZE e VACUUM: declaração e comando exato."""

from __future__ import annotations

from typing import Any

import pytest

from dbcheckup.interventions import get_intervention, render_sql


@pytest.mark.parametrize(
    ("intervention", "params", "sql"),
    [
        (
            "postgresql.indexes.drop",
            {"schema": "public", "index": 'idx "x"'},
            'DROP INDEX CONCURRENTLY "public"."idx ""x"""',
        ),
        (
            "mysql.indexes.drop",
            {"schema": "shop", "table": "orders", "index": "idx`dup"},
            "ALTER TABLE `shop`.`orders` DROP INDEX `idx``dup`",
        ),
        (
            "postgresql.tables.analyze",
            {"schema": "public", "table": "orders"},
            'ANALYZE "public"."orders"',
        ),
        (
            "mysql.tables.analyze",
            {"schema": "shop", "table": "or`ders"},
            "ANALYZE TABLE `shop`.`or``ders`",
        ),
        (
            "mysql.tables.optimize",
            {"schema": "shop", "table": "orders"},
            "OPTIMIZE TABLE `shop`.`orders`",
        ),
        (
            "postgresql.tables.vacuum",
            {"schema": "public", "table": "orders"},
            'VACUUM (ANALYZE) "public"."orders"',
        ),
    ],
)
def test_declared_with_identifiers_quoted(
    intervention: str, params: dict[str, Any], sql: str
) -> None:
    item = get_intervention(intervention)
    assert render_sql(item, params) == sql
    assert all(p.kind == "ident" for p in item.params)
    # manutenção pode demorar: tempo limite próprio, maior que o das leituras
    assert item.timeout_ms is not None
    assert item.timeout_ms >= 600_000
    for texts in (item.title, item.description, item.effect):
        assert texts["pt"]
        assert texts["en"]
