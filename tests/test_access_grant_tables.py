"""Conceder e revogar em várias tabelas de uma vez: comandos, ordem e validação."""

from __future__ import annotations

from typing import Any

import pytest

from dbcheckup.interventions import (
    InterventionError,
    get_intervention,
    render_sql,
    render_statements,
)
from dbcheckup.interventions.catalog import MAX_REPEAT_TABLES, Intervention, Param

PG: dict[str, Any] = {
    "tables": [["vendas", "pedidos"], ["vendas", "itens"], ["rh", "folha"]],
    "privs": "SELECT,INSERT",
    "grantee": "ana",
}
MY: dict[str, Any] = {
    "tables": [["shop", "orders"], ["crm", "leads"]],
    "privs": ["SELECT"],
    "user": "ana",
    "host": "%",
}
TEXTS = {"pt": "x", "en": "x"}


def test_postgres_one_command_per_table_after_usage_of_each_schema() -> None:
    """USAGE uma vez por schema, depois um GRANT por tabela, na ordem."""
    item = get_intervention("postgresql.access.grant_tables")
    tables = [
        'GRANT SELECT, INSERT ON TABLE "vendas"."pedidos" TO "ana"',
        'GRANT SELECT, INSERT ON TABLE "vendas"."itens" TO "ana"',
        'GRANT SELECT, INSERT ON TABLE "rh"."folha" TO "ana"',
    ]
    assert render_statements(item, PG) == tables
    assert render_statements(item, {**PG, "with_usage": False}) == tables
    assert render_statements(item, {**PG, "with_usage": True}) == [
        'GRANT USAGE ON SCHEMA "vendas" TO "ana"',
        'GRANT USAGE ON SCHEMA "rh" TO "ana"',
        *tables,
    ]
    # a prévia mostra exatamente o que roda
    assert render_sql(item, PG) == ";\n".join(tables)


def test_revoke_and_mysql_commands() -> None:
    revoke = get_intervention("postgresql.access.revoke_tables")
    assert render_statements(revoke, {**PG, "tables": [["s", "t"]], "option_only": True}) == [
        'REVOKE GRANT OPTION FOR SELECT, INSERT ON TABLE "s"."t" FROM "ana"'
    ]
    grant = get_intervention("mysql.access.grant_tables")
    assert render_statements(grant, {**MY, "with_option": True}) == [
        "GRANT SELECT ON `shop`.`orders` TO 'ana'@'%' WITH GRANT OPTION",
        "GRANT SELECT ON `crm`.`leads` TO 'ana'@'%' WITH GRANT OPTION",
    ]
    my_revoke = get_intervention("mysql.access.revoke_tables")
    assert render_statements(my_revoke, {**MY, "privs": "GRANT OPTION"})[0] == (
        "REVOKE GRANT OPTION ON `shop`.`orders` FROM 'ana'@'%'"
    )


def test_quotes_names_and_drops_repeated_tables() -> None:
    """aspas do banco em cada nome; tabela repetida entra uma vez."""
    item = get_intervention("mysql.access.grant_tables")
    params = {**MY, "tables": [["a`b", "x; DROP"], ["a`b", "x; DROP"]]}
    assert render_statements(item, params) == ["GRANT SELECT ON `a``b`.`x; DROP` TO 'ana'@'%'"]


@pytest.mark.parametrize(
    "tables", [[], None, "s.t", ["s.t"], [["s"]], [["s", ""]], [["s", 1]], [["s", "t", "u"]]]
)
def test_bad_lists_are_refused(tables: Any) -> None:
    item = get_intervention("postgresql.access.grant_tables")
    with pytest.raises(InterventionError) as exc:
        render_sql(item, {**PG, "tables": tables})
    assert exc.value.code == "invalid_params"


def test_limit_and_switch_value() -> None:
    """até 2.000 tabelas de uma vez; o USAGE só aceita verdadeiro ou falso."""
    item = get_intervention("postgresql.access.grant_tables")
    many = [["s", f"t{n}"] for n in range(MAX_REPEAT_TABLES)]
    assert len(render_statements(item, {**PG, "tables": many})) == MAX_REPEAT_TABLES
    with pytest.raises(InterventionError):
        render_statements(item, {**PG, "tables": [*many, ["s", "mais"]]})
    with pytest.raises(InterventionError):
        render_statements(item, {**PG, "with_usage": "DROP"})


def test_declaration_rules() -> None:
    """Um `switch` só existe com `repeat_before`, e `tables` só em lote."""

    def make(**change: Any) -> Intervention:
        base: dict[str, Any] = {
            "id": "x",
            "engine": "postgresql",
            "title": TEXTS,
            "description": TEXTS,
            "effect": TEXTS,
        }
        return Intervention(**{**base, **change})

    with pytest.raises(ValueError, match="lote"):
        make(sql="GRANT {t:table}", params=(Param("t", "tables"),))
    with pytest.raises(ValueError, match="switch"):
        make(sql="SELECT 1", params=(Param("u", "switch"),))
