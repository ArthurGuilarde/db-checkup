"""Regras de índices e tabelas (PostgreSQL 17, MySQL 8.4) contra o banco de exemplo.

O banco `shop` do ambiente de teste traz de propósito: índice sem uso, índice duplicado, índice
redundante e (só no PostgreSQL) chave estrangeira sem índice. As regras que dependem de tamanho
ou de volume não disparam num banco pequeno; para provar que a consulta delas funciona, o teste
roda a mesma regra com os limites zerados.
"""

from __future__ import annotations

import copy
from collections.abc import Iterator
from typing import Any

import pytest

from dbcheckup.dbaccess import ConnectionParams, Session, open_session
from dbcheckup.diagnostics import Finding, run_rules
from dbcheckup.rules import load_catalog
from testenv.settings import SampleDatabase


def _session(db: SampleDatabase) -> Session:
    return open_session(
        ConnectionParams(
            engine="postgresql" if db.engine == "postgresql" else "mysql",
            host=db.host,
            port=db.port,
            username=db.user,
            password=db.password,
            database=db.database,
        )
    )


# bancos com regras de índices e tabelas no pacote embutido
ENGINES = ["postgresql", "mysql"]


@pytest.fixture(params=ENGINES)
def db(request: pytest.FixtureRequest, pg_db: SampleDatabase) -> SampleDatabase:
    return pg_db if request.param == "postgresql" else request.getfixturevalue("mysql_db")


@pytest.fixture
def session(db: SampleDatabase) -> Iterator[Session]:
    s = _session(db)
    try:
        yield s
    finally:
        s.close()


def _rules(session: Session, area: str | None = None) -> list[dict[str, Any]]:
    catalog = load_catalog()
    selection = catalog.select(session.server_version)
    assert selection["status"] == "exact"
    assert selection["target"] is not None
    rules = catalog.rules_for(session.server_version.engine, selection["target"])
    return [r for r in rules if area is None or r["area"] == area]


def _by_rule(findings: list[Finding], suffix: str) -> dict[str, Finding]:
    return {f["object"]: f for f in findings if f["rule_id"].endswith(suffix)}


def _schema(engine: str) -> str:
    return "public" if engine == "postgresql" else "shop"


def test_index_and_table_rules_run_without_errors(session: Session) -> None:
    rules = _rules(session, "indexes") + _rules(session, "tables")
    assert len(rules) >= 4
    result = run_rules(session, rules, language="en")
    assert result["errors"] == []


def test_unused_duplicate_and_redundant_indexes(session: Session, db: SampleDatabase) -> None:
    result = run_rules(session, _rules(session, "indexes"), language="pt")
    assert result["errors"] == []
    schema = _schema(db.engine)
    unused = _by_rule(result["findings"], ".indexes.unused")
    assert f"{schema}.idx_customers_created_at" in unused
    duplicate = _by_rule(result["findings"], ".indexes.duplicate")
    assert f"{schema}.idx_orders_customer_dup" in duplicate
    assert f"{schema}.idx_orders_customer" not in duplicate  # fica o original
    dup = duplicate[f"{schema}.idx_orders_customer_dup"]
    assert dup["values"]["duplicate_of"] == "idx_orders_customer"
    assert dup["suggested_sql_kind"] == "intervention"
    assert "idx_orders_customer_dup" in (dup["suggested_sql"] or "")
    redundant = _by_rule(result["findings"], ".indexes.redundant")
    assert f"{schema}.idx_orders_status" in redundant
    covered = redundant[f"{schema}.idx_orders_status"]["values"]["covered_by"]
    assert covered == "idx_orders_status_created"
    # índices de chave primária e UNIQUE nunca aparecem como sem uso
    assert not [o for o in unused if o.endswith(("_pkey", ".PRIMARY", "_key", ".email", ".sku"))]


def test_postgres_foreign_key_without_index(pg_db: SampleDatabase) -> None:
    s = _session(pg_db)
    try:
        result = run_rules(s, _rules(s, "indexes"), language="pt")
    finally:
        s.close()
    fk = _by_rule(result["findings"], ".indexes.fk_without_index")
    assert "public.order_items (product_id)" in fk
    item = fk["public.order_items (product_id)"]
    assert item["severity"] == "warning"  # 60 mil linhas
    expected = 'CREATE INDEX CONCURRENTLY ON "public"."order_items" (product_id);'
    assert item["suggested_sql"] == expected
    # order_id é a primeira coluna da chave primária: tem índice
    assert not [o for o in fk if "order_id" in o]


def _without_limits(rule: dict[str, Any]) -> dict[str, Any]:
    zeroed = copy.deepcopy(rule)
    for condition in zeroed["finding"].get("conditions", []):
        if condition["op"] != "gte":
            continue
        if "param" in condition:
            # o limite da regra passa a valer 0 (padrão do parâmetro)
            for param in zeroed["params"]:
                if param["id"] == condition["param"]:
                    param.update(default=0, min=0)
        else:
            condition["value"] = 0
    return zeroed


def test_size_rules_query_works_with_zero_limits(session: Session, db: SampleDatabase) -> None:
    rules = [r for r in _rules(session) if r["finding"].get("conditions")]
    assert rules, "esperava regras com limites de tamanho ou volume"
    normal = run_rules(session, rules, language="pt")
    assert normal["errors"] == []
    zeroed = run_rules(session, [_without_limits(r) for r in rules], language="pt")
    assert zeroed["errors"] == []
    # sem limites, a tabela de pedidos (a maior do exemplo) aparece em alguma regra de tamanho
    assert any(f["object"] == f"{_schema(db.engine)}.orders" for f in zeroed["findings"])
