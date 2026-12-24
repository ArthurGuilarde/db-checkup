"""GRANT OPTION como opção explícita das intervenções de permissão."""

from __future__ import annotations

import pytest

from dbcheckup.interventions import access_grants  # noqa: F401  (registra as intervenções)
from dbcheckup.interventions.catalog import InterventionError, get_intervention, render_sql


def test_grant_has_the_option_only_when_asked() -> None:
    """sem a opção o comando sai como sempre; com ela, `WITH GRANT OPTION`."""
    item = get_intervention("postgresql.access.grant_table")
    base = {"schema": "s", "table": "t", "privs": "SELECT", "grantee": "u"}
    assert render_sql(item, base) == 'GRANT SELECT ON TABLE "s"."t" TO "u"'
    assert (
        render_sql(item, {**base, "with_option": True})
        == 'GRANT SELECT ON TABLE "s"."t" TO "u" WITH GRANT OPTION'
    )
    assert render_sql(item, {**base, "with_option": False}) == render_sql(item, base)


def test_option_flag_only_accepts_booleans() -> None:
    item = get_intervention("postgresql.access.grant_table")
    params = {"schema": "s", "table": "t", "privs": "SELECT", "grantee": "u"}
    with pytest.raises(InterventionError):
        render_sql(item, {**params, "with_option": "'; DROP TABLE x; --"})


def test_revoke_only_the_option() -> None:
    """PostgreSQL com REVOKE GRANT OPTION FOR; MySQL com a palavra na lista."""
    pg = get_intervention("postgresql.access.revoke_schema")
    assert (
        render_sql(pg, {"schema": "s", "privs": "USAGE", "grantee": "u", "option_only": True})
        == 'REVOKE GRANT OPTION FOR USAGE ON SCHEMA "s" FROM "u"'
    )
    my = get_intervention("mysql.access.revoke_global")
    assert (
        render_sql(my, {"privs": ["GRANT OPTION"], "user": "u", "host": "%"})
        == "REVOKE GRANT OPTION ON *.* FROM 'u'@'%'"
    )
    grant = get_intervention("mysql.access.grant_global")
    with pytest.raises(InterventionError):
        render_sql(grant, {"privs": ["GRANT OPTION"], "user": "u", "host": "%"})


def test_super_is_a_global_choice_in_mysql() -> None:
    grant = get_intervention("mysql.access.grant_global")
    assert (
        render_sql(grant, {"privs": ["SUPER"], "user": "u", "host": "%", "with_option": True})
        == "GRANT SUPER ON *.* TO 'u'@'%' WITH GRANT OPTION"
    )


def test_mysql_dynamic_privileges_of_all_privileges_are_known() -> None:
    """as dinâmicas que o ALL PRIVILEGES do MySQL 8.0.46 dá e ficavam fora do clone."""
    grant = get_intervention("mysql.access.grant_global")
    sql = render_sql(
        grant,
        {
            "privs": ["AUDIT_ABORT_EXEMPT", "GROUP_REPLICATION_STREAM", "INNODB_REDO_LOG_ENABLE"],
            "user": "u",
            "host": "%",
        },
    )
    assert sql.startswith("GRANT AUDIT_ABORT_EXEMPT, GROUP_REPLICATION_STREAM")
