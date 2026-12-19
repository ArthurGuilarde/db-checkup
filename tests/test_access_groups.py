"""Intervenções de grupo: comandos exatos, textos, prévia e bloqueios."""

from __future__ import annotations

from typing import Any

import pytest

from dbcheckup.dbaccess import (
    ServerVersion,
    parse_mysql_version,
    parse_postgres_version,
)
from dbcheckup.interventions import (
    InterventionError,
    all_interventions,
    get_intervention,
    render_sql,
    render_statements,
)
from dbcheckup.server import NotReadOnlyError, read_group_check


def test_postgres_commands_are_exact() -> None:
    """PostgreSQL."""
    cases = {
        "create": ({"group": "g"}, 'CREATE ROLE "g" NOLOGIN'),
        "drop": ({"group": "g"}, 'DROP ROLE "g"'),
        "add_member": ({"group": "g", "user": "u"}, 'GRANT "g" TO "u"'),
        "remove_member": ({"group": "g", "user": "u"}, 'REVOKE "g" FROM "u"'),
    }
    for name, (params, sql) in cases.items():
        item = get_intervention(f"postgresql.access.group.{name}")
        assert render_statements(item, params) == [sql]


def test_postgres_names_are_quoted() -> None:
    item = get_intervention("postgresql.access.group.add_member")
    assert render_sql(item, {"group": 'a"b', "user": "x y"}) == 'GRANT "a""b" TO "x y"'


def test_mysql_commands_are_exact() -> None:
    """MySQL 8.0+."""
    one = {"group": "g"}
    member = {"group": "g", "user": "u", "host": "10.%"}
    assert render_statements(get_intervention("mysql.access.group.create"), one) == [
        "CREATE ROLE 'g'"
    ]
    assert render_statements(get_intervention("mysql.access.group.drop"), one) == ["DROP ROLE 'g'"]
    assert render_statements(get_intervention("mysql.access.group.add_member"), member) == [
        "GRANT 'g' TO 'u'@'10.%'"
    ]
    assert render_statements(get_intervention("mysql.access.group.remove_member"), member) == [
        "REVOKE 'g' FROM 'u'@'10.%'"
    ]


def test_mysql_add_member_can_also_set_the_default_role() -> None:
    """Opção de role padrão ao adicionar."""
    item = get_intervention("mysql.access.group.add_member_default")
    assert render_statements(item, {"group": "g", "user": "o'neil", "host": "%"}) == [
        "GRANT 'g' TO 'o''neil'@'%'",
        "SET DEFAULT ROLE ALL TO 'o''neil'@'%'",
    ]


def test_missing_account_host_is_refused() -> None:
    with pytest.raises(InterventionError) as err:
        render_sql(get_intervention("mysql.access.group.add_member"), {"group": "g", "user": "u"})
    assert err.value.code == "invalid_params"


def test_every_group_intervention_has_texts_docs_and_effect() -> None:
    """Comando exato, efeito e documentação, em pt e en."""
    items = [i for i in all_interventions() if ".access.group." in i.id]
    assert len(items) == 4 + 5
    for item in items:
        assert item.docs
        assert all(url.startswith("https://") for url, _ in item.docs)
        assert item.applies
        for field in (item.title, item.description, item.effect, item.applies):
            assert field["pt"]
            assert field["en"]
    assert {i.id for i in items if i.needs_groups} == {i.id for i in items if i.engine == "mysql"}
    assert {i.id for i in items if i.group_impact_param} == {
        "postgresql.access.group.drop",
        "mysql.access.group.drop",
    }


class Session:
    """Sessão simulada que responde às leituras de grupo."""

    def __init__(self, version: ServerVersion, rows: dict[str, list[tuple[Any, ...]]]) -> None:
        self.server_version = version
        self.read_only = True
        self.rows = rows

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        for key, rows in self.rows.items():
            if key in sql:
                if key == "pg_shdepend":
                    return [(self.rows["owned"][0][0] if params[1] == "o" else rows[0][0],)]
                return rows
        raise AssertionError(sql)


PG = parse_postgres_version(170012)


def _pg(owned: int, privileges: int, members: int = 2) -> Session:
    return Session(
        PG,
        {
            "FROM pg_catalog.pg_roles": [(16000,)],
            "pg_auth_members": [(members,)],
            "owned": [(owned,)],
            "pg_shdepend": [(privileges,)],
        },
    )


def test_postgres_drop_preview_shows_members_and_dependents() -> None:
    """Quantos membros e quantos objetos dependem."""
    check = read_group_check(_pg(0, 0, members=3), "g")  # type: ignore[arg-type]
    assert (check["members"], check["owned_objects"], check["privileges"]) == (3, 0, 0)
    assert check["blocked"] is False


def test_postgres_group_with_objects_blocks_the_drop() -> None:
    """DROP OWNED/REASSIGN OWNED não são feitos sozinhos."""
    check = read_group_check(_pg(4, 1), "g")  # type: ignore[arg-type]
    assert check["blocked"] is True
    assert check["reason"] == "has_objects"
    assert check["owned_objects"] == 4
    assert check["message"]
    assert "DROP OWNED" in check["message"]["pt"]
    assert "REASSIGN OWNED" in check["message"]["en"]


def test_mysql_57_and_mariadb_have_no_groups() -> None:
    """MySQL 5.7 indisponível, com mensagem clara."""
    for version in (parse_mysql_version("5.7.44"), parse_mysql_version("10.11.6-MariaDB")):
        check = read_group_check(Session(version, {}), "g")  # type: ignore[arg-type]
        assert check["supported"] is False
        assert check["blocked"] is True
        assert check["reason"] == "unsupported_version"
        assert check["message"]
        assert "MySQL 8.0" in check["message"]["pt"]
        assert "MySQL 8.0" in check["message"]["en"]


def test_mysql_80_counts_members_and_privileges() -> None:
    session = Session(
        parse_mysql_version("8.0.42"),
        {
            "FROM mysql.user": [(1,)],
            "role_edges": [(5,)],
            "mysql.db": [(2,)],
            "tables_priv": [(1,)],
            "columns_priv": [(0,)],
            "procs_priv": [(0,)],
        },
    )
    check = read_group_check(session, "g")  # type: ignore[arg-type]
    assert (check["exists"], check["members"], check["privileges"]) == (True, 5, 3)
    assert check["blocked"] is False


def test_read_requires_a_read_only_session() -> None:
    session = _pg(0, 0)
    session.read_only = False
    with pytest.raises(NotReadOnlyError):
        read_group_check(session, "g")  # type: ignore[arg-type]
