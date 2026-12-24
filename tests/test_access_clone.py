"""Clonar permissões: diferença, ordem, exclusões, avisos e intervenções novas (sessão
simulada; os bancos reais estão em tests/integration/test_access_clone_live.py)."""

from __future__ import annotations

from typing import Any

import pytest

from dbcheckup.access.clone import read_clone_plan
from dbcheckup.access.grants import AccessGrantsError
from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import (
    QueryResult,
    ServerVersion,
    parse_mysql_version,
    parse_postgres_version,
)
from dbcheckup.interventions import InterventionError, get_intervention, render_statements
from dbcheckup.server import NotReadOnlyError, read_grant_state


def _codes(plan: Any) -> list[str]:
    return [w["code"] for w in plan["warnings"]]


def _warning(plan: Any, code: str) -> Any:
    return next(w for w in plan["warnings"] if w["code"] == code)


class PgFake:
    """Responde às leituras do PostgreSQL pelo trecho característico de cada consulta."""

    def __init__(  # noqa: PLR0913
        self,
        *,
        read_only: bool = True,
        roles: list[tuple[Any, ...]] | None = None,
        acls: list[tuple[Any, ...]] | None = None,
        owned: list[tuple[Any, ...]] | None = None,
        extra: list[tuple[Any, ...]] | None = None,
        defaults: list[tuple[Any, ...]] | None = None,
        members: list[tuple[Any, ...]] | None = None,
    ) -> None:
        self.read_only = read_only
        self.roles = [("a", False), ("b", False)] if roles is None else roles
        self.acls = acls or []
        self.owned = owned or []
        self.extra = extra or []
        self.defaults = defaults or []
        self.members = members or []
        self.version: ServerVersion = parse_postgres_version(160004)
        self.me = "app"

    @property
    def server_version(self) -> ServerVersion:
        return self.version

    def close(self) -> None:
        pass

    def fetch_all(  # noqa: PLR0911
        self, sql: str, params: tuple[Any, ...] = ()
    ) -> list[tuple[Any, ...]]:
        if "session_user" in sql:
            return [(self.me,)]
        if "FROM pg_catalog.pg_roles WHERE rolname" in sql:
            return [r for r in self.roles if r[0] in params[0]]
        if "aclexplode(d.datacl)" in sql:
            return self.acls
        if "SELECT r.rolname::text," in sql:
            return self.owned
        if "pg_attribute" in sql:
            return self.extra
        if "pg_default_acl" in sql:
            return self.defaults
        if "pg_auth_members" in sql:
            return self.members
        raise AssertionError(sql)


def _acl(  # noqa: PLR0913, PLR0917
    kind: str,
    schema: str,
    name: str,
    who: str,
    priv: str,
    owner: str = "dono",
    option: bool = False,
) -> tuple[Any, ...]:
    return (kind, schema, name, owner, who, priv, option)


def _plan(session: Any, source: str = "a", target: str = "b") -> Any:
    return read_clone_plan(session, source, "", target, "")


def test_gives_all_to_a_target_without_permissions() -> None:
    """Destino sem nada recebe tudo da origem, como conceder por objeto."""
    session = PgFake(
        acls=[
            _acl("database", "", "shop", "a", "CONNECT"),
            _acl("schema", "s", "s", "a", "USAGE"),
            _acl("table", "s", "t", "a", "SELECT"),
            _acl("table", "s", "t", "a", "INSERT"),
        ]
    )
    plan = _plan(session)
    assert plan["counts"] == {"grant": 3, "revoke": 0, "join": 0, "leave": 0}
    assert [a["summary"] for a in plan["actions"]] == [
        'GRANT CONNECT ON DATABASE "shop" TO "b"',
        'GRANT USAGE ON SCHEMA "s" TO "b"',
        'GRANT SELECT, INSERT ON TABLE "s"."t" TO "b"',
    ]
    assert plan["source"] == "a"
    assert plan["target"] == "b"


def test_target_ends_equal_removing_the_difference() -> None:
    """O que só o destino tem sai; a lista é exata, sem ALL."""
    session = PgFake(
        acls=[
            _acl("table", "s", "t", "a", "SELECT"),
            _acl("table", "s", "t", "b", "SELECT"),
            _acl("table", "s", "t", "b", "DELETE"),
            _acl("table", "s", "t", "b", "UPDATE"),
            _acl("sequence", "s", "t_seq", "b", "USAGE"),
        ]
    )
    plan = _plan(session)
    assert [(i["kind"], i["object"], i["privileges"]) for i in plan["items"]] == [
        ("revoke", "s.t", ["UPDATE", "DELETE"]),
        ("revoke", "s.t_seq", ["USAGE"]),
    ]
    assert plan["actions"][0]["intervention"] == "postgresql.access.revoke_table"
    assert plan["actions"][1]["intervention"] == "postgresql.access.revoke_sequence"
    assert plan["actions"][1]["summary"] == 'REVOKE USAGE ON SEQUENCE "s"."t_seq" FROM "b"'
    assert "ALL" not in plan["actions"][0]["summary"]


def test_identical_permissions_give_an_empty_plan() -> None:
    """Nada a mudar, plano vazio."""
    session = PgFake(
        acls=[_acl("table", "s", "t", "a", "SELECT"), _acl("table", "s", "t", "b", "SELECT")],
        members=[("g", "a", False), ("g", "b", False)],
    )
    plan = _plan(session)
    assert plan["actions"] == []
    assert plan["items"] == []
    assert plan["counts"] == {"grant": 0, "revoke": 0, "join": 0, "leave": 0}


def test_actions_order_join_grant_revoke_leave() -> None:
    """Entrar nos grupos, conceder, revogar e sair dos grupos."""
    session = PgFake(
        acls=[_acl("schema", "s", "s", "b", "CREATE"), _acl("table", "s", "t", "a", "SELECT")],
        members=[("novo", "a", False), ("velho", "b", False)],
    )
    plan = _plan(session)
    assert [
        (i["kind"], a["intervention"]) for i, a in zip(plan["items"], plan["actions"], strict=True)
    ] == [
        ("join", "postgresql.access.group.add_member"),
        ("grant", "postgresql.access.grant_table"),
        ("revoke", "postgresql.access.revoke_schema"),
        ("leave", "postgresql.access.group.remove_member"),
    ]
    assert plan["actions"][0]["params"] == {"group": "novo", "user": "b"}
    assert [i["action"] for i in plan["items"]] == [0, 1, 2, 3]
    assert plan["counts"] == {"grant": 1, "revoke": 1, "join": 1, "leave": 1}


def test_objects_owned_by_source_or_target_are_left_out_and_counted() -> None:
    """Ser dono não é permissão; entra no aviso com a contagem."""
    session = PgFake(
        acls=[
            _acl("table", "s", "meu", "a", "SELECT", owner="a"),
            _acl("table", "s", "dele", "b", "SELECT", owner="b"),
            _acl("table", "s", "livre", "a", "SELECT"),
        ],
        owned=[("a", 4), ("b", 2)],
    )
    plan = _plan(session)
    assert [i["object"] for i in plan["items"]] == ["s.livre"]
    warning = _warning(plan, "owned_objects")
    assert warning["count"] == 6
    assert warning["details"] == {"source": 4, "target": 2}


def test_default_privileges_are_one_action_per_owner_schema_and_type() -> None:
    """Permissões padrão por dono, schema e tipo (tabelas e sequências à parte)."""
    session = PgFake(
        defaults=[
            ("dono", "s", "r", "a", "SELECT", False),
            ("dono", "s", "S", "a", "USAGE", False),
            ("dono", "s", "r", "b", "INSERT", False),
            ("dono", "", "r", "a", "SELECT", False),  # sem schema: só aviso
            ("a", "s", "r", "b", "SELECT", False),  # dono é a origem: fora
        ]
    )
    plan = _plan(session)
    assert [a["summary"] for a in plan["actions"]] == [
        'ALTER DEFAULT PRIVILEGES FOR ROLE "dono" IN SCHEMA "s" GRANT SELECT ON TABLES TO "b"',
        'ALTER DEFAULT PRIVILEGES FOR ROLE "dono" IN SCHEMA "s" GRANT USAGE ON SEQUENCES TO "b"',
        'ALTER DEFAULT PRIVILEGES FOR ROLE "dono" IN SCHEMA "s" REVOKE INSERT ON TABLES FROM "b"',
    ]
    assert _warning(plan, "global_defaults")["count"] == 1


def test_clones_grant_option_of_postgres_objects() -> None:
    """GRANT OPTION é clonado (B fica igual a A): conceder com a opção, tirar só a
    opção, e revogar a permissão inteira quando a origem não a tem."""
    session = PgFake(
        acls=[
            _acl("table", "s", "t", "a", "SELECT", option=True),
            _acl("table", "s", "t", "b", "SELECT"),
            _acl("table", "s", "u", "b", "SELECT", option=True),
            _acl("table", "s", "v", "a", "SELECT"),
            _acl("table", "s", "v", "b", "SELECT", option=True),
        ],
    )
    plan = _plan(session)
    assert [(i["kind"], i["object"], i["option"]) for i in plan["items"]] == [
        ("grant", "s.t", True),
        ("revoke", "s.u", False),
        ("revoke", "s.v", True),
    ]
    assert [a["summary"] for a in plan["actions"]] == [
        'GRANT SELECT ON TABLE "s"."t" TO "b" WITH GRANT OPTION',
        'REVOKE SELECT ON TABLE "s"."u" FROM "b"',
        'REVOKE GRANT OPTION FOR SELECT ON TABLE "s"."v" FROM "b"',
    ]
    assert not [c for c in _codes(plan) if c == "grant_option"]


def test_warnings_for_columns_routines_superuser_other_database_and_attributes() -> None:
    """O que fica fora aparece com a contagem (superusuário só clona para
    superusuário)."""
    session = PgFake(
        roles=[("a", True), ("b", True)],
        extra=[("column", "a", 3), ("column", "b", 1), ("routine", "b", 2)],
    )
    plan = _plan(session)
    assert _codes(plan)[0] == "attributes_not_cloned"
    assert _warning(plan, "column_privileges")["details"] == {"source": 3, "target": 1}
    assert _warning(plan, "routine_privileges")["details"] == {"source": 0, "target": 2}
    assert _warning(plan, "superuser")["count"] == 1
    assert "other_database" in _codes(plan)
    assert not [c for c in _codes(plan) if c in ("owned_objects", "grant_option")]


def test_privilege_unknown_to_the_catalog_is_a_warning_not_a_command() -> None:
    """Permissão que o catálogo não aceita vira aviso."""
    session = PgFake(
        acls=[_acl("table", "s", "t", "a", "SELECT"), _acl("table", "s", "t", "a", "NOVA")]
    )
    plan = _plan(session)
    assert [a["summary"] for a in plan["actions"]] == ['GRANT SELECT ON TABLE "s"."t" TO "b"']
    assert _warning(plan, "unknown_privilege")["details"]["privileges"] == ["s.t: NOVA"]


def test_refusals() -> None:
    """Só em leitura; origem igual ao destino e papel inexistente são recusados."""
    with pytest.raises(NotReadOnlyError):
        _plan(PgFake(read_only=False))
    with pytest.raises(AccessGrantsError) as same:
        _plan(PgFake(), "a", "a")
    assert same.value.code == "invalid_params"
    with pytest.raises(AccessGrantsError) as missing:
        _plan(PgFake(roles=[("a", False)]))
    assert missing.value.code == "role_not_found"
    assert missing.value.details == {"name": "b"}
    with pytest.raises(AccessGrantsError):
        _plan(PgFake(), "", "b")


class MyFake:
    def __init__(
        self,
        *,
        accounts: list[tuple[str, str]] | None = None,
        tables: dict[str, list[dict[str, Any]]] | None = None,
        edges: list[tuple[Any, ...]] | None = None,
        defaults: list[tuple[Any, ...]] | None = None,
        version: str = "8.0.42",
    ) -> None:
        self.read_only = True
        self.accounts = [("a", "%"), ("b", "%")] if accounts is None else accounts
        self.tables = tables or {}
        self.edges = edges or []
        self.defaults = defaults or []
        self.version: ServerVersion = parse_mysql_version(version)
        self.me = "app@%"

    @property
    def server_version(self) -> ServerVersion:
        return self.version

    def close(self) -> None:
        pass

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        if "CURRENT_USER()" in sql:
            return [(self.me,)]
        if "account_locked FROM mysql.user" in sql:
            found = [a for a in self.accounts if a[0] == params[0]]
            return [(u, h, "N") for u, h in found if len(params) == 1 or h == params[1]]
        if "FROM mysql.role_edges" in sql:
            return self.edges
        if "FROM mysql.default_roles" in sql:
            return self.defaults
        if "mysql.columns_priv" in sql:
            return [tuple(r.values()) for r in self.tables.get("columns", [])]
        if "mysql.procs_priv" in sql:
            return [tuple(r.values()) for r in self.tables.get("routines", [])]
        raise AssertionError(sql)

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
        key = (
            "user"
            if "FROM mysql.user" in sql
            else "global"
            if "global_grants" in sql
            else "db"
            if "FROM mysql.db" in sql
            else "tables"
        )
        rows = self.tables.get(key, [])
        columns = list(dict.fromkeys(c for r in rows for c in r))
        return QueryResult(columns, [tuple(r.get(c, "N") for c in columns) for r in rows])


def _user_row(user: str, **privs: str) -> dict[str, Any]:
    return {"user": user, "host": "%", "grant_priv": "N", **privs}


def _my_plan(session: Any) -> Any:
    return read_clone_plan(session, "a", "%", "b", "%")


def test_mysql_global_database_and_table_levels() -> None:
    """Global (estática e dinâmica), banco (EXECUTE, LOCK TABLES...) e tabela."""
    session = MyFake(
        tables={
            "user": [
                _user_row("a", select_priv="Y", process_priv="Y"),
                _user_row("b", select_priv="Y", reload_priv="Y"),
            ],
            "global": [
                {"user": "a", "host": "%", "priv": "BACKUP_ADMIN", "with_grant_option": "N"}
            ],
            "db": [
                {
                    "user": "a",
                    "host": "%",
                    "db": "d",
                    "select_priv": "Y",
                    "lock_tables_priv": "Y",
                    "execute_priv": "Y",
                    "grant_priv": "N",
                },
                {
                    "user": "b",
                    "host": "%",
                    "db": "d",
                    "select_priv": "Y",
                    "event_priv": "Y",
                    "grant_priv": "N",
                },
            ],
            "tables": [
                {
                    "user": "a",
                    "host": "%",
                    "db": "d",
                    "table_name": "t",
                    "table_priv": "Select,Show view",
                },
                {
                    "user": "b",
                    "host": "%",
                    "db": "d",
                    "table_name": "t",
                    "table_priv": "Delete,Grant",
                },
            ],
        }
    )
    plan = _my_plan(session)
    assert [
        (i["kind"], a["summary"]) for i, a in zip(plan["items"], plan["actions"], strict=True)
    ] == [
        ("grant", "GRANT PROCESS, BACKUP_ADMIN ON *.* TO 'b'@'%'"),
        ("grant", "GRANT LOCK TABLES, EXECUTE ON `d`.* TO 'b'@'%'"),
        ("grant", "GRANT SELECT, SHOW VIEW ON `d`.`t` TO 'b'@'%'"),
        ("revoke", "REVOKE RELOAD ON *.* FROM 'b'@'%'"),
        ("revoke", "REVOKE EVENT ON `d`.* FROM 'b'@'%'"),
        ("revoke", "REVOKE DELETE ON `d`.`t` FROM 'b'@'%'"),
    ]
    # B tinha Grant em d.t, mas A não tem a tabela com a opção: revoga tudo o que sobra
    assert not [w for w in plan["warnings"] if w["code"] == "grant_option"]
    assert plan["source"] == "a@%"
    assert plan["target"] == "b@%"


def test_mysql_roles_with_default_flag_and_leaving() -> None:
    """Roles de que a origem é membro, com a marca de role padrão."""
    session = MyFake(
        edges=[
            ("r1", "%", "a", "%", "N"),
            ("r2", "%", "a", "%", "N"),
            ("r3", "%", "b", "%", "N"),
            ("rh", "host", "a", "%", "N"),
        ],
        defaults=[("r1", "%", "a", "%")],
    )
    plan = _my_plan(session)
    assert [
        (i["kind"], a["intervention"], a["params"]["group"])
        for i, a in zip(plan["items"], plan["actions"], strict=True)
    ] == [
        ("join", "mysql.access.group.add_member_default", "r1"),
        ("join", "mysql.access.group.add_member", "r2"),
        ("leave", "mysql.access.group.remove_member", "r3"),
    ]
    assert _warning(plan, "role_host")["count"] == 1


def test_mysql_57_has_no_roles_and_warns() -> None:
    plan = _my_plan(MyFake(version="5.7.44"))
    assert "no_roles" in _codes(plan)
    assert plan["counts"]["join"] == 0


def test_mysql_refusals() -> None:
    """Conta inexistente e origem igual ao destino."""
    with pytest.raises(AccessGrantsError) as missing:
        _my_plan(MyFake(accounts=[("a", "%")]))
    assert missing.value.code == "account_not_found"
    with pytest.raises(AccessGrantsError) as same:
        read_clone_plan(MyFake(), "a", "%", "a", "%")  # type: ignore[arg-type]
    assert same.value.code == "invalid_params"


def test_new_sequence_interventions_render_exact_commands() -> None:
    grant = get_intervention("postgresql.access.grant_sequence")
    params = {"schema": "s", "sequence": "q", "privs": ["USAGE", "UPDATE"], "grantee": "g"}
    assert render_statements(grant, params) == ['GRANT USAGE, UPDATE ON SEQUENCE "s"."q" TO "g"']
    revoke = get_intervention("postgresql.access.revoke_sequence")
    assert render_statements(revoke, {**params, "privs": ["SELECT"]}) == [
        'REVOKE SELECT ON SEQUENCE "s"."q" FROM "g"'
    ]
    assert grant.grants == "sequence"
    with pytest.raises(InterventionError):
        render_statements(grant, {**params, "privs": ["SELECT; DROP"]})


def test_maintain_is_accepted_on_a_table_only() -> None:
    """MAINTAIN em tabela; os demais níveis seguem como estavam."""
    table = get_intervention("postgresql.access.grant_table")
    out = render_statements(
        table, {"schema": "s", "table": "t", "privs": ["MAINTAIN"], "grantee": "g"}
    )
    assert out == ['GRANT MAINTAIN ON TABLE "s"."t" TO "g"']
    all_tables = get_intervention("postgresql.access.grant_all_tables")
    with pytest.raises(InterventionError):
        render_statements(
            all_tables,
            {"schema": "s", "privs": ["MAINTAIN"], "seq_privs": ["USAGE"], "grantee": "g"},
        )


def test_new_mysql_global_and_widened_database_interventions() -> None:
    """`ON *.*` e o nível de banco com todas as permissões que o MySQL guarda."""
    grant = get_intervention("mysql.access.grant_global")
    assert render_statements(
        grant,
        {"privs": ["SUPER", "BACKUP_ADMIN", "CREATE TEMPORARY TABLES"], "user": "u", "host": "%"},
    ) == ["GRANT SUPER, BACKUP_ADMIN, CREATE TEMPORARY TABLES ON *.* TO 'u'@'%'"]
    revoke = get_intervention("mysql.access.revoke_global")
    assert render_statements(revoke, {"privs": ["RELOAD"], "user": "u", "host": "h"}) == [
        "REVOKE RELOAD ON *.* FROM 'u'@'h'"
    ]
    assert grant.grants == "global"
    database = get_intervention("mysql.access.grant_database")
    for priv in ("EXECUTE", "LOCK TABLES", "CREATE ROUTINE", "ALTER ROUTINE", "EVENT"):
        assert render_statements(
            database, {"database": "d", "privs": [priv], "user": "u", "host": "%"}
        )
    table = get_intervention("mysql.access.grant_table")
    with pytest.raises(InterventionError):
        render_statements(
            table, {"database": "d", "table": "t", "privs": ["EVENT"], "user": "u", "host": "%"}
        )


def test_new_default_interventions_per_object_type() -> None:
    """Permissão padrão de só tabelas ou só sequências."""
    tables = get_intervention("postgresql.access.grant_default_tables")
    out = render_statements(
        tables, {"owner": "o", "schema": "s", "privs": ["SELECT", "MAINTAIN"], "grantee": "g"}
    )
    assert out == [
        'ALTER DEFAULT PRIVILEGES FOR ROLE "o" IN SCHEMA "s" '
        'GRANT SELECT, MAINTAIN ON TABLES TO "g"'
    ]
    seqs = get_intervention("postgresql.access.revoke_default_sequences")
    out = render_statements(seqs, {"owner": "o", "schema": "s", "privs": ["USAGE"], "grantee": "g"})
    assert out == [
        'ALTER DEFAULT PRIVILEGES FOR ROLE "o" IN SCHEMA "s" REVOKE USAGE ON SEQUENCES FROM "g"'
    ]


class StateFake:
    def __init__(self, engine: str) -> None:
        self.sql: list[str] = []
        self.version: ServerVersion = (
            parse_postgres_version(160004)
            if engine == "postgresql"
            else parse_mysql_version("8.0.42")
        )

    @property
    def server_version(self) -> ServerVersion:
        return self.version

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        self.sql.append(sql)
        if "mysql.global_grants" in sql:
            return [("BACKUP_ADMIN",)]
        return [("USAGE",)]

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
        return QueryResult(
            ["user", "host", "super_priv", "grant_priv", "create_tmp_table_priv"],
            [("u", "%", "Y", "Y", "Y")],
        )


def test_grant_state_reads_sequences_and_global_level() -> None:
    """O antes e depois cobre sequência (PostgreSQL) e global (MySQL)."""
    pg = StateFake("postgresql")
    got = read_grant_state(
        pg,  # type: ignore[arg-type]
        "postgresql",
        "sequence",
        {"schema": "s", "sequence": "q", "grantee": "g"},
    )
    assert got == ["USAGE"]
    assert "pg_class" in pg.sql[0]
    my = StateFake("mysql")
    got = read_grant_state(my, "mysql", "global", {"user": "u", "host": "%"})  # type: ignore[arg-type]
    assert got == ["BACKUP_ADMIN", "CREATE TEMPORARY TABLES", "SUPER"]


def test_bridge_command(monkeypatch: pytest.MonkeyPatch) -> None:
    """O comando da ponte devolve o plano e traduz os erros."""
    session = PgFake(acls=[_acl("table", "s", "t", "a", "SELECT")])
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
    ok = api.call("access.clone_plan", {"id": cid, "source": "a", "target": "b"})
    assert ok["ok"] is True
    assert ok["result"]["actions"][0]["intervention"] == "postgresql.access.grant_table"
    same = api.call("access.clone_plan", {"id": cid, "source": "a", "target": "a"})
    assert same["ok"] is False
    assert same["error"]["code"] == "invalid_params"


def test_postgres_protected_targets() -> None:
    """O usuário da conexão nunca é destino; superusuário só clona para
    superusuário: os dois lados iguais, com o aviso."""
    own = PgFake()
    own.me = "b"
    with pytest.raises(AccessGrantsError) as conn:
        _plan(own)
    assert conn.value.code == "protected_target"
    assert conn.value.details == {"name": "b", "reason": "connection_user"}
    with pytest.raises(AccessGrantsError) as sup:
        _plan(PgFake(roles=[("a", False), ("b", True)]))
    assert sup.value.details["reason"] == "superuser"
    with pytest.raises(AccessGrantsError) as src:
        _plan(PgFake(roles=[("a", True), ("b", False)]))
    assert src.value.details == {"name": "b", "reason": "source_superuser"}
    assert "superuser" in _codes(_plan(PgFake(roles=[("a", True), ("b", True)])))


def test_mysql_protected_targets() -> None:
    """No MySQL o root e a conta da conexão nunca são destino; admin (SUPER,
    SYSTEM_USER ou ALL global) só clona para admin."""
    own = MyFake()
    own.me = "b@%"
    with pytest.raises(AccessGrantsError) as conn:
        _my_plan(own)
    assert conn.value.details["reason"] == "connection_user"
    root_fake: Any = MyFake(accounts=[("a", "%"), ("root", "%")])
    with pytest.raises(AccessGrantsError) as root:
        read_clone_plan(root_fake, "a", "%", "root", "%")
    assert root.value.details == {"name": "root@%", "reason": "admin"}
    admin = MyFake(tables={"user": [_user_row("a"), _user_row("b", super_priv="Y")]})
    with pytest.raises(AccessGrantsError) as sup:
        _my_plan(admin)
    assert sup.value.code == "protected_target"
    system_user = {"user": "b", "host": "%", "priv": "SYSTEM_USER", "with_grant_option": "N"}
    dyn = MyFake(tables={"global": [system_user]})
    with pytest.raises(AccessGrantsError):
        _my_plan(dyn)
    source_admin = MyFake(tables={"user": [_user_row("a", super_priv="Y"), _user_row("b")]})
    with pytest.raises(AccessGrantsError) as src:
        _my_plan(source_admin)
    assert src.value.details == {"name": "b@%", "reason": "source_admin"}
    both = MyFake(tables={"user": [_user_row("a", super_priv="Y"), _user_row("b", super_priv="Y")]})
    assert _my_plan(both)["engine"] == "mysql"


def test_mysql_clones_grant_option_by_level() -> None:
    """no MySQL o direito de repassar vale para o nível inteiro (global, banco, tabela):
    a origem com ele e o destino sem -> conceder com a opção; o contrário -> tirar só a opção."""
    session = MyFake(
        tables={
            "user": [
                {**_user_row("a", select_priv="Y", super_priv="Y"), "grant_priv": "Y"},
                _user_row("b", select_priv="Y", super_priv="Y"),
            ],
            "db": [
                {"user": "a", "host": "%", "db": "d", "select_priv": "Y", "grant_priv": "N"},
                {"user": "b", "host": "%", "db": "d", "select_priv": "Y", "grant_priv": "Y"},
            ],
            "tables": [
                {
                    "user": "a",
                    "host": "%",
                    "db": "d",
                    "table_name": "t",
                    "table_priv": "Select,Grant",
                },
                {
                    "user": "b",
                    "host": "%",
                    "db": "d",
                    "table_name": "t",
                    "table_priv": "Select",
                },
            ],
        }
    )
    plan = _my_plan(session)
    assert [a["summary"] for a in plan["actions"]] == [
        "GRANT SELECT, SUPER ON *.* TO 'b'@'%' WITH GRANT OPTION",
        "GRANT SELECT ON `d`.`t` TO 'b'@'%' WITH GRANT OPTION",
        "REVOKE GRANT OPTION ON `d`.* FROM 'b'@'%'",
    ]
    assert [i["option"] for i in plan["items"]] == [True, True, True]
