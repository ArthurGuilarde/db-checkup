"""Reconciliar permissões: plano, ações ordenadas e comando da ponte (sessão simulada)."""

from __future__ import annotations

from typing import Any

import pytest

from dbcheckup.access.grants import AccessGrantsError
from dbcheckup.access.reconcile import ALL_TABLES_THRESHOLD, read_reconcile_plan
from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import ServerVersion, parse_mysql_version, parse_postgres_version
from dbcheckup.interventions import get_intervention, render_statements
from dbcheckup.server import NotReadOnlyError


class Fake:
    def __init__(
        self,
        engine: str = "postgresql",
        *,
        read_only: bool = True,
        missing: list[tuple[Any, ...]] | None = None,
        owners: list[tuple[Any, ...]] | None = None,
        defaults: list[tuple[Any, ...]] | None = None,
    ) -> None:
        self.engine = engine
        self.read_only = read_only
        self.closed = False
        self.missing = missing or []
        self.owners = owners or []
        self.defaults = defaults or []
        self.sql: list[str] = []
        self.params: list[Any] = []
        self.version: ServerVersion = (
            parse_postgres_version(160004)
            if engine == "postgresql"
            else parse_mysql_version("8.0.42")
        )

    @property
    def server_version(self) -> ServerVersion:
        return self.version

    def close(self) -> None:
        pass

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        self.sql.append(sql)
        self.params.append(params)
        if "FROM pg_catalog.pg_roles WHERE rolname" in sql:
            return [(42,)] if params[0] == "grp" else []
        if "pg_catalog.pg_namespace n\nWHERE n.nspname <>" in sql:
            return [("s",)]
        if "has_schema_privilege" in sql:
            return self.missing
        if "pg_catalog.pg_roles r ON" in sql:
            return self.owners
        if "pg_default_acl" in sql:
            return self.defaults
        raise AssertionError(sql)


def _table(name: str, owner: str, missing: list[str], kind: str = "table") -> tuple[Any, ...]:
    return (kind, "s", name, owner, missing)


def test_lists_objects_without_expected_permission_and_ignores_complete_ones() -> None:
    """Só entram objetos com permissão faltando, com dono e o que falta."""
    session = Fake(
        missing=[
            ("schema", "s", "s", "dono", []),
            _table("a", "dono", ["SELECT"]),
            _table("b", "outro", []),
            _table("v", "outro", ["SELECT"], "view"),
        ]
    )
    plan = read_reconcile_plan(session, "grp", "s", "read")  # type: ignore[arg-type]
    assert plan["applicable"] is True
    assert [(i["object"], i["type"], i["owner"], i["missing"]) for i in plan["items"]] == [
        ("s.a", "table", "dono", ["SELECT"]),
        ("s.v", "view", "outro", ["SELECT"]),
    ]
    # o modelo vira a lista que o banco confere: leitura = SELECT em tabelas e sequências
    assert session.params[2][3] == ["SELECT"]  # sequências
    assert session.params[2][5] == ["SELECT"]  # tabelas


def test_model_expands_what_is_checked() -> None:
    """O modelo escolhido decide o que se espera; `all` confere uma a uma."""
    session = Fake()
    read_reconcile_plan(session, "grp", "s", "read_write")  # type: ignore[arg-type]
    assert session.params[2][5] == ["SELECT", "INSERT", "UPDATE", "DELETE"]
    session = Fake()
    read_reconcile_plan(session, "grp", "s", "all")  # type: ignore[arg-type]
    assert "ALL" not in session.params[2][5]
    assert "TRIGGER" in session.params[2][5]
    assert "MAINTAIN" not in session.params[2][5]  # só a partir do 17


def test_missing_defaults_per_owner_unless_already_given() -> None:
    """Schema sem permissão padrão para um dono que cria objetos."""
    session = Fake(
        owners=[("s", "dono", False), ("s", "ok", False), ("s", "grp", False)],
        defaults=[
            ("s", "ok", "r", "SELECT"),
            ("s", "ok", "S", "SELECT"),
            ("", "dono", "S", "SELECT"),
        ],
    )
    plan = read_reconcile_plan(session, "grp", "s", "read")  # type: ignore[arg-type]
    assert [(i["kind"], i["object"], i["owner"], i["missing"]) for i in plan["items"]] == [
        ("missing_default", "s", "dono", ["SELECT"])
    ]
    action = plan["actions"][0]
    assert action["intervention"] == "postgresql.access.grant_default"
    assert action["params"] == {
        "owner": "dono",
        "schema": "s",
        "privs": ["SELECT"],
        "seq_privs": ["SELECT"],
        "grantee": "grp",
    }


def test_actions_are_ordered_and_render_with_the_grant_interventions() -> None:
    """Schema, depois um GRANT por tabela, depois o padrão; a prévia mostra tudo."""
    session = Fake(
        missing=[
            ("schema", "s", "s", "dono", ["USAGE"]),
            _table("a", "dono", ["SELECT"]),
            _table("b", "outro", ["SELECT"]),
        ],
        owners=[("s", "dono", True)],
    )
    plan = read_reconcile_plan(session, "grp", "s", "read")  # type: ignore[arg-type]
    assert [a["intervention"] for a in plan["actions"]] == [
        "postgresql.access.grant_schema",
        "postgresql.access.grant_table",
        "postgresql.access.grant_table",
        "postgresql.access.grant_default",
    ]
    assert plan["warnings"] == ["superuser_owner"]
    commands = [
        render_statements(get_intervention(a["intervention"]), a["params"]) for a in plan["actions"]
    ]
    assert commands[0] == ['GRANT USAGE ON SCHEMA "s" TO "grp"']
    assert commands[1] == ['GRANT SELECT ON TABLE "s"."a" TO "grp"']
    assert commands[3][0].startswith('ALTER DEFAULT PRIVILEGES FOR ROLE "dono" IN SCHEMA "s"')
    assert plan["actions"][1]["summary"] == 'GRANT SELECT ON TABLE "s"."a" TO "grp"'


def test_sequences_or_many_tables_use_grant_on_all_tables() -> None:
    """`GRANT ... ON ALL TABLES IN SCHEMA` quando há sequência ou muitas tabelas."""
    many = Fake(missing=[_table(f"t{i}", "d", ["SELECT"]) for i in range(ALL_TABLES_THRESHOLD + 1)])
    plan = read_reconcile_plan(many, "grp", "s", "read")  # type: ignore[arg-type]
    assert [a["intervention"] for a in plan["actions"]] == ["postgresql.access.grant_all_tables"]
    seq = Fake(missing=[_table("t_id_seq", "d", ["SELECT"], "sequence")])
    plan = read_reconcile_plan(seq, "grp", "s", "read")  # type: ignore[arg-type]
    assert [a["intervention"] for a in plan["actions"]] == ["postgresql.access.grant_all_tables"]
    params = plan["actions"][0]["params"]
    statements = render_statements(get_intervention(plan["actions"][0]["intervention"]), params)
    assert statements == [
        'GRANT SELECT ON ALL TABLES IN SCHEMA "s" TO "grp"',
        'GRANT SELECT ON ALL SEQUENCES IN SCHEMA "s" TO "grp"',
    ]


def test_mysql_is_not_applicable_with_explanation() -> None:
    session = Fake("mysql")
    plan = read_reconcile_plan(session, "g", None, "read")  # type: ignore[arg-type]
    assert plan["applicable"] is False
    assert plan["items"] == []
    assert plan["actions"] == []
    assert plan["warnings"] == ["mysql_not_applicable"]
    assert "banco.*" in plan["explanation"]["pt"]
    assert session.sql == []  # nem consulta o servidor


def test_refusals() -> None:
    with pytest.raises(NotReadOnlyError):
        read_reconcile_plan(Fake(read_only=False), "grp", "s", "read")  # type: ignore[arg-type]
    with pytest.raises(AccessGrantsError):
        read_reconcile_plan(Fake(), "", "s", "read")  # type: ignore[arg-type]
    with pytest.raises(AccessGrantsError):
        read_reconcile_plan(Fake(), "grp", "s", "tudo")  # type: ignore[arg-type]
    with pytest.raises(AccessGrantsError) as err:
        read_reconcile_plan(Fake(), "nao", "s", "read")  # type: ignore[arg-type]
    assert err.value.code == "role_not_found"


def test_bridge_command(monkeypatch: pytest.MonkeyPatch) -> None:
    """O comando da ponte devolve o plano."""
    session = Fake(missing=[_table("a", "d", ["SELECT"])])
    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", lambda _p: session)
    api = BridgeApi()
    form = {
        "name": "X",
        "engine": "postgresql",
        "host": "h",
        "port": 1,
        "username": "u",
        "database": "shop",
    }
    cid = int(api.call("connections.create", {"connection": form, "password": "p"})["result"]["id"])
    ok = api.call(
        "access.reconcile_plan", {"id": cid, "group": "grp", "schema": "s", "model": "read"}
    )
    assert ok["ok"] is True
    assert ok["result"]["actions"][0]["intervention"] == "postgresql.access.grant_table"
    bad = api.call("access.reconcile_plan", {"id": cid, "group": "grp", "model": "x"})
    assert bad["ok"] is False
    assert bad["error"]["code"] == "invalid_params"
