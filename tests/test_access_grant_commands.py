"""Conceder e revogar permissões: comandos exatos, quoting, modelos e validação."""

from __future__ import annotations

from typing import Any

import pytest

from dbcheckup.interventions import (
    InterventionError,
    all_interventions,
    get_intervention,
    render_sql,
    render_statements,
)
from dbcheckup.interventions.access_grants import PERMISSION_MODELS, model_privileges


def test_postgres_levels_have_exact_commands() -> None:
    cases: list[tuple[str, dict[str, Any], list[str]]] = [
        (
            "grant_database",
            {"database": "shop", "privs": ["CONNECT"], "grantee": "g"},
            ['GRANT CONNECT ON DATABASE "shop" TO "g"'],
        ),
        (
            "grant_schema",
            {"schema": "public", "privs": ["USAGE"], "grantee": "g"},
            ['GRANT USAGE ON SCHEMA "public" TO "g"'],
        ),
        (
            "revoke_table",
            {"schema": "s", "table": "t", "privs": ["SELECT", "INSERT"], "grantee": "g"},
            ['REVOKE SELECT, INSERT ON TABLE "s"."t" FROM "g"'],
        ),
        (
            "grant_all_tables",
            {"schema": "s", "privs": ["SELECT"], "seq_privs": ["SELECT"], "grantee": "g"},
            [
                'GRANT SELECT ON ALL TABLES IN SCHEMA "s" TO "g"',
                'GRANT SELECT ON ALL SEQUENCES IN SCHEMA "s" TO "g"',
            ],
        ),
        (
            "revoke_all_tables",
            {"schema": "s", "privs": ["ALL"], "seq_privs": ["ALL"], "grantee": "g"},
            [
                'REVOKE ALL ON ALL TABLES IN SCHEMA "s" FROM "g"',
                'REVOKE ALL ON ALL SEQUENCES IN SCHEMA "s" FROM "g"',
            ],
        ),
    ]
    for name, params, expected in cases:
        item = get_intervention(f"postgresql.access.{name}")
        assert render_statements(item, params) == expected


def test_postgres_default_privileges_commands() -> None:
    params = {
        "owner": "dono",
        "schema": "s",
        "privs": ["SELECT"],
        "seq_privs": ["USAGE", "SELECT"],
        "grantee": "g",
    }
    grant = get_intervention("postgresql.access.grant_default")
    assert render_statements(grant, params) == [
        'ALTER DEFAULT PRIVILEGES FOR ROLE "dono" IN SCHEMA "s" GRANT SELECT ON TABLES TO "g"',
        'ALTER DEFAULT PRIVILEGES FOR ROLE "dono" IN SCHEMA "s" '
        'GRANT USAGE, SELECT ON SEQUENCES TO "g"',
    ]
    revoke = get_intervention("postgresql.access.revoke_default")
    assert render_statements(revoke, params) == [
        'ALTER DEFAULT PRIVILEGES FOR ROLE "dono" IN SCHEMA "s" REVOKE SELECT ON TABLES FROM "g"',
        'ALTER DEFAULT PRIVILEGES FOR ROLE "dono" IN SCHEMA "s" '
        'REVOKE USAGE, SELECT ON SEQUENCES FROM "g"',
    ]


def test_mysql_commands_cover_new_tables_at_database_level() -> None:
    grant = get_intervention("mysql.access.grant_database")
    assert render_sql(
        grant, {"database": "shop", "privs": ["SELECT"], "user": "u", "host": "%"}
    ) == ("GRANT SELECT ON `shop`.* TO 'u'@'%'")
    assert "depois" in grant.description["pt"]
    assert "later" in grant.description["en"]
    table = get_intervention("mysql.access.revoke_table")
    assert (
        render_sql(
            table,
            {
                "database": "shop",
                "table": "t",
                "privs": ["SELECT", "SHOW VIEW"],
                "user": "u",
                "host": "h",
            },
        )
        == "REVOKE SELECT, SHOW VIEW ON `shop`.`t` FROM 'u'@'h'"
    )
    everything = get_intervention("mysql.access.grant_database")
    assert (
        render_sql(
            everything, {"database": "d", "privs": ["ALL PRIVILEGES"], "user": "u", "host": "%"}
        )
        == "GRANT ALL PRIVILEGES ON `d`.* TO 'u'@'%'"
    )


def test_quoting_of_names() -> None:
    """Aspas e injeção nos nomes."""
    item = get_intervention("postgresql.access.grant_table")
    sql = render_sql(
        item, {"schema": 's"x', "table": "t; DROP", "privs": ["select"], "grantee": 'g"1'}
    )
    assert sql == 'GRANT SELECT ON TABLE "s""x"."t; DROP" TO "g""1"'
    my = get_intervention("mysql.access.grant_table")
    assert (
        render_sql(
            my, {"database": "d`b", "table": "t", "privs": ["SELECT"], "user": "o'n", "host": "%"}
        )
        == "GRANT SELECT ON `d``b`.`t` TO 'o''n'@'%'"
    )


@pytest.mark.parametrize(
    ("intervention", "privs"),
    [
        ("postgresql.access.grant_table", ["SELECT; DROP TABLE x"]),
        ("postgresql.access.grant_table", ["SELECT WITH GRANT OPTION"]),
        ("postgresql.access.grant_table", ["ALL", "SELECT"]),
        ("postgresql.access.grant_table", []),
        ("postgresql.access.grant_table", ["USAGE"]),
        ("mysql.access.grant_database", ["GRANT OPTION"]),
    ],
)
def test_bad_privileges_are_refused(intervention: str, privs: list[str]) -> None:
    """GRANT OPTION nunca entra."""
    item = get_intervention(intervention)
    params: dict[str, Any] = {"privs": privs}
    for param in item.params:
        params.setdefault(param.name, "x")
    with pytest.raises(InterventionError) as exc:
        render_sql(item, params)
    assert exc.value.code == "invalid_params"


def test_grant_option_only_comes_from_the_explicit_flag() -> None:
    """O direito de repassar só entra se o parâmetro `with_option`
    (flag, desligado por padrão) for ligado; nunca por lista de permissões nem por texto fixo."""
    mine = [
        i
        for i in all_interventions()
        if ".access." in i.id and ".access.group." not in i.id and ".access.user." not in i.id
    ]
    # 14 de permissão + 8 de clonagem (sequência, padrão de tabelas e de sequências, global; cada um
    # conceder e revogar) + 4 de lote (várias tabelas: conceder e revogar, nos dois bancos)
    assert len(mine) == 26
    for item in mine:
        assert "GRANT OPTION" not in item.sql.upper().replace("{", "")
        for param in item.params:
            if param.kind == "flag":
                continue
            # só o REVOKE do MySQL aceita a palavra, para tirar o direito
            grants = ".access.grant_" in item.id
            assert all(
                "OPTION" not in c.upper() or (not grants and c == "GRANT OPTION")
                for c in param.choices
            )
        if ".access.grant_" in item.id:
            assert any(p.name == "with_option" and p.kind == "flag" for p in item.params)


def test_models_list_their_permissions_including_sequences() -> None:
    assert [m.id for m in PERMISSION_MODELS] == ["read", "read_write", "all", "admin"]
    # SUPER só no nível global do MySQL
    assert model_privileges("mysql", "admin", "global") == ("SUPER",)
    assert model_privileges("mysql", "all", "global") == ("ALL PRIVILEGES",)
    assert model_privileges("postgresql", "read", "table") == ("SELECT",)
    assert model_privileges("postgresql", "read_write", "sequence") == ("USAGE", "SELECT", "UPDATE")
    assert model_privileges("postgresql", "all", "schema") == ("ALL",)
    assert model_privileges("mysql", "read_write", "database")[:2] == ("SELECT", "INSERT")
    with pytest.raises(ValueError, match="sequence"):
        model_privileges("mysql", "read", "sequence")
    # toda permissão de modelo é aceita pelo catálogo
    for model in PERMISSION_MODELS:
        for engine, targets in model.includes.items():
            level = {"postgresql": "grant_table", "mysql": "grant_database"}[engine]
            item = get_intervention(f"{engine}.access.{level}")
            privs = targets.get("table" if engine == "postgresql" else "database")
            if privs is None:  # o modelo `admin` só existe no nível global
                continue
            params: dict[str, Any] = {"privs": list(privs)}
            for param in item.params:
                if param.kind != "flag":
                    params.setdefault(param.name, "x")
            render_sql(item, params)


def test_default_privileges_description_explains_owner_scope() -> None:
    item = get_intervention("postgresql.access.grant_default")
    assert "dono" in item.description["pt"]
    assert "owner" in item.description["en"]
    assert item.grants == "default"
    assert get_intervention("postgresql.access.grant_all_tables").grants == "all_tables"
