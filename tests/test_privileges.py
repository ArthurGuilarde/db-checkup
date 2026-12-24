"""Permissões por recurso: catálogo, verificação com sessão simulada e comandos da ponte."""

from __future__ import annotations

from typing import Any

import pytest

import dbcheckup.interventions  # noqa: F401  (registra as intervenções)
from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import (
    DbAccessError,
    ErrorKind,
    QueryResult,
    ServerVersion,
    parse_mysql_version,
    parse_postgres_version,
)
from dbcheckup.interventions.catalog import all_interventions
from dbcheckup.privileges import (
    ACTION_GROUPS,
    CATEGORIES,
    FEATURES,
    NotReadOnlyError,
    action_group,
    catalog_for,
    check_privileges,
    parse_grants,
)
from dbcheckup.privileges.catalog import engine_rule
from dbcheckup.privileges.probe import MYSQL_CHECKS, PG_CHECKS

PG17 = parse_postgres_version(170012)
PG16 = parse_postgres_version(160004)
MY8 = parse_mysql_version("8.0.36")

# papéis que o PostgreSQL concede por herança
PG_INHERITS = {"pg_monitor": {"pg_read_all_stats", "pg_read_all_settings"}}


class PgFake:
    """Sessão PostgreSQL simulada: o usuário tem `roles`, pode ser super e ter a extensão."""

    read_only = True

    def __init__(  # noqa: PLR0913
        self,
        *,
        superuser: bool = False,
        createrole: bool = False,
        roles: set[str] | None = None,
        extension: bool = False,
        existing: set[str] | None = None,
        fail: set[str] | None = None,
        version: ServerVersion = PG17,
    ) -> None:
        granted = set(roles or ())
        for role in list(granted):
            granted |= PG_INHERITS.get(role, set())
        self.superuser, self.createrole = superuser, createrole
        self.roles, self.extension = granted, extension
        self.existing = (
            existing if existing is not None else {"pg_maintain"} if version.major >= 17 else set()
        )
        self.fail = fail or set()
        self.server_version = version
        self.sql: list[str] = []

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        self.sql.append(sql)
        for token in self.fail:
            if token in sql or token in params:
                raise DbAccessError(ErrorKind.QUERY_FAILED, f"falhou: {token}")
        if "rolsuper" in sql:
            return [(self.superuser, self.createrole)]
        if "pg_has_role" in sql:
            role = params[0]
            if role == "pg_maintain" and role not in self.existing:
                return [(False,)]
            return [(self.superuser or role in self.roles,)]
        if "pg_extension" in sql:
            return [(self.extension,)]
        raise AssertionError(sql)

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
        return QueryResult([], self.fetch_all(sql, params))

    def close(self) -> None:
        pass


class MyFake:
    """Sessão MySQL simulada: devolve `grants` no SHOW GRANTS e nega leitura em `denied`."""

    read_only = True

    def __init__(  # noqa: PLR0913
        self,
        grants: list[str],
        *,
        denied: set[str] | None = None,
        missing: set[str] | None = None,
        fail_grants: bool = False,
        role_grants: list[str] | None = None,
        version: ServerVersion = MY8,
    ) -> None:
        self.grants, self.denied, self.missing = grants, denied or set(), missing or set()
        self.fail_grants, self.role_grants = fail_grants, role_grants
        self.server_version = version
        self.sql: list[str] = []

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        self.sql.append(sql)
        if sql.startswith("SHOW GRANTS FOR"):
            assert self.role_grants is not None
            return [(g,) for g in self.role_grants]
        if sql.startswith("SHOW GRANTS"):
            if self.fail_grants:
                raise DbAccessError(ErrorKind.PERMISSION_DENIED, "sem acesso")
            return [(g,) for g in self.grants]
        if "CURRENT_ROLE" in sql:
            return [("`leitor`@`%`" if self.role_grants is not None else "NONE",)]
        if sql.startswith("SELECT 1 FROM"):
            table = sql.split()[3]
            if table in self.missing:
                raise DbAccessError(ErrorKind.QUERY_FAILED, "Table doesn't exist")
            if table.split(".")[0] in self.denied or table in self.denied:
                raise DbAccessError(ErrorKind.PERMISSION_DENIED, "denied")
            return []
        raise AssertionError(sql)

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
        return QueryResult([], self.fetch_all(sql, params))

    def close(self) -> None:
        pass


ROOT = [
    "GRANT ALL PRIVILEGES ON *.* TO `root`@`%` WITH GRANT OPTION",
    "GRANT PROXY ON ``@`` TO `root`@`%` WITH GRANT OPTION",
]
READER = [
    "GRANT USAGE ON *.* TO `app`@`%`",
    "GRANT SELECT, SHOW VIEW ON `loja`.* TO `app`@`%`",
]
MONITOR = [
    "GRANT PROCESS ON *.* TO `app`@`%`",
    "GRANT SELECT, SHOW VIEW ON `loja`.* TO `app`@`%`",
    "GRANT SELECT ON `performance_schema`.* TO `app`@`%`",
    "GRANT SELECT ON `sys`.* TO `app`@`%`",
    "GRANT SELECT ON `mysql`.* TO `app`@`%`",
]
OPERATOR = [
    "GRANT PROCESS, CONNECTION_ADMIN ON *.* TO `app`@`%`",
    "GRANT SELECT, INSERT, INDEX, ALTER ON `loja`.* TO `app`@`%`",
    "GRANT SELECT ON `performance_schema`.* TO `app`@`%`",
    "GRANT SELECT ON `sys`.* TO `app`@`%`",
    "GRANT SELECT ON `mysql`.* TO `app`@`%`",
]
MY_SYSTEM = {"performance_schema", "sys", "mysql"}


def pg(session: PgFake) -> dict[str, Any]:
    return dict(check_privileges(session, "postgresql", session.server_version))  # type: ignore[arg-type]


def my(session: MyFake) -> dict[str, Any]:
    return dict(check_privileges(session, "mysql", session.server_version))  # type: ignore[arg-type]


def status(report: dict[str, Any], feature: str) -> str:
    return str(report["features"][feature]["status"])


# --- catálogo ------------------------------------------------------------------


def test_catalog_has_four_levels_in_order_with_names_and_scripts() -> None:
    """Categorias em escada, nome e descrição PT/EN, privilégios e GRANT por motor."""
    assert [c["id"] for c in CATEGORIES] == [
        "leitura",
        "monitoramento",
        "operacao",
        "administracao",
    ]
    for cat in CATEGORIES:
        for lang in ("pt", "en"):
            assert cat["name"][lang]
            assert cat["description"][lang]
        for engine in (cat["postgresql"], cat["mysql"]):
            assert engine["privileges"]
            for lang in ("pt", "en"):
                assert all(p[lang] for p in engine["privileges"])
                script = engine["grant_script"][lang]
                assert "GRANT" in script or "ALTER ROLE" in script
    assert "usuario_app" in CATEGORIES[0]["postgresql"]["grant_script"]["pt"]
    assert "app_user" in CATEGORIES[0]["postgresql"]["grant_script"]["en"]
    assert "'usuario_app'@'%'" in CATEGORIES[3]["mysql"]["grant_script"]["pt"]
    assert "'app_user'@'%'" in CATEGORIES[3]["mysql"]["grant_script"]["en"]


def test_every_feature_points_to_a_valid_category_and_known_checks() -> None:
    """Cada recurso tem categoria válida e só cita verificações que a leitura produz."""
    ids = [f["id"] for f in FEATURES]
    assert len(ids) == len(set(ids))
    valid = {c["id"] for c in CATEGORIES}
    known = {"postgresql": set(PG_CHECKS), "mysql": set(MYSQL_CHECKS)}
    for feature in FEATURES:
        assert feature["category"] in valid
        for engine in ("postgresql", "mysql"):
            rule = engine_rule(feature, engine)
            if rule is None:
                continue
            for groups in (rule["requires"], rule.get("partial_without", [])):
                for group in groups:
                    assert group
                    assert set(group) <= known[engine], (feature["id"], group)
    for cat in CATEGORIES:
        for engine in ("postgresql", "mysql"):
            for group in cat[engine]["checks"]:  # type: ignore[literal-required]
                assert set(group) <= known[engine]


def test_catalog_covers_screens_tabs_and_action_groups_but_not_local_screens() -> None:
    """Telas, abas do Diagnóstico e grupos de ações; telas locais ficam de fora."""
    ids = {f["id"] for f in FEATURES}
    assert {"diagnostics", "sql-editor", "er-diagram", "compare"} <= ids
    assert {"connections", "actions", "settings"}.isdisjoint(ids)
    assert {
        "overview",
        "tables-indexes",
        "clients",
        "access-log",
        "locks",
        "server",
        "users",  # Usuários e Acessos numa aba só
        "queries",
        "audit",
        "listen",
    } <= ids
    assert set(ACTION_GROUPS) == {
        "sessions.kill",
        "maintenance",
        "config",
        "extension",
        "access.write",
        "audit.rollout",
    }


def test_every_registered_intervention_falls_in_a_known_action_group() -> None:
    """Toda intervenção registrada cai num grupo de ações conhecido."""
    items = all_interventions()
    assert items
    for item in items:
        assert action_group(item.id) in ACTION_GROUPS, item.id
    assert action_group("postgresql.sessions.cancel") == "sessions.kill"
    assert action_group("mysql.tables.optimize") == "maintenance"
    assert action_group("mysql.perf.enable_history_long") == "config"
    assert action_group("postgresql.pgss.create_extension") == "extension"
    assert action_group("audit.rollout.create_trigger") == "audit.rollout"
    with pytest.raises(KeyError):
        action_group("postgresql.nada.faz")


def test_catalog_for_engine_lists_only_features_that_exist_there() -> None:
    """O catálogo de um motor traz categorias e recursos dele."""
    pg_cat, my_cat = catalog_for("postgresql"), catalog_for("mysql")
    assert pg_cat["categories"][0]["id"] == "leitura"
    assert "extension" in {f["id"] for f in pg_cat["features"]}
    assert "extension" not in {f["id"] for f in my_cat["features"]}
    assert catalog_for("mariadb")["engine"] == "mysql"


def test_catalog_has_check_labels_and_intervention_groups() -> None:
    """O catálogo rotula cada verificação (PT/EN) e agrupa as intervenções do motor."""
    for engine, checks in (("postgresql", PG_CHECKS), ("mysql", MYSQL_CHECKS)):
        cat = catalog_for(engine)
        for check in checks:
            assert cat["check_labels"][check]["pt"]
            assert cat["check_labels"][check]["en"]
        groups = cat["intervention_groups"]
        assert groups
        assert set(groups.values()) <= set(ACTION_GROUPS)
    assert catalog_for("postgresql")["intervention_groups"]["postgresql.sessions.cancel"] == (
        "sessions.kill"
    )
    assert catalog_for("mysql")["segment_groups"]["tables"] == "maintenance"


# --- PostgreSQL ----------------------------------------------------------------


def test_postgres_superuser_has_everything() -> None:
    """Superusuário implica todos os papéis; nível administração."""
    report = pg(PgFake(superuser=True, createrole=True, extension=True))
    assert report["level"] == "administracao"
    assert all(report["checks"][k] is True for k in ("pg_monitor", "pg_maintain", "superuser"))
    assert {s["status"] for s in report["features"].values()} == {"ok"}


def test_postgres_read_only_user() -> None:
    """Usuário só de leitura: nível leitura, abas de monitoramento parciais."""
    report = pg(PgFake())
    assert report["level"] == "leitura"
    assert report["checks"]["pg_monitor"] is False
    assert status(report, "tables-indexes") == "ok"
    assert status(report, "sql-editor") == "ok"
    assert status(report, "clients") == "partial"
    assert report["features"]["clients"]["missing"] == ["pg_read_all_stats"]
    assert status(report, "queries") == "partial"
    assert status(report, "access-log") == "blocked"
    assert status(report, "extension") == "blocked"
    assert status(report, "sessions.kill") == "partial"
    assert status(report, "maintenance") == "partial"
    assert report["categories"]["monitoramento"]["met"] is False


def test_postgres_monitoring_user() -> None:
    """pg_monitor e a extensão: nível monitoramento; pg_read_all_* por herança."""
    report = pg(PgFake(roles={"pg_monitor"}, extension=True))
    assert report["level"] == "monitoramento"
    assert report["checks"]["pg_read_all_stats"] is True
    assert report["checks"]["pg_read_all_settings"] is True
    assert status(report, "clients") == "ok"
    assert status(report, "queries") == "ok"
    assert status(report, "overview") == "ok"
    # access-log pede também pg_read_server_files
    assert status(report, "access-log") == "blocked"
    assert report["features"]["access-log"]["missing"] == ["pg_read_server_files"]
    assert report["categories"]["operacao"]["missing"] == ["pg_signal_backend"]


def test_postgres_monitoring_without_extension_is_partial_queries() -> None:
    """Sem a extensão pg_stat_statements, Consultas fica parcial."""
    report = pg(PgFake(roles={"pg_monitor"}))
    assert status(report, "queries") == "partial"
    assert report["features"]["queries"]["missing"] == ["pg_stat_statements"]
    assert report["level"] == "leitura"


def test_postgres_operator_user_and_pg_maintain_before_17() -> None:
    """Operador (pg_signal_backend); pg_maintain não existe no 16: falso com nota."""
    roles = {"pg_monitor", "pg_signal_backend"}
    report = pg(PgFake(roles=roles, extension=True))
    assert report["level"] == "operacao"
    assert status(report, "sessions.kill") == "ok"
    assert status(report, "maintenance") == "partial"
    assert report["notes"] == []
    old = pg(PgFake(roles=roles, extension=True, version=PG16))
    assert old["checks"]["pg_maintain"] is False
    assert old["notes"] == ["pg_maintain_unavailable"]
    with_maintain = pg(PgFake(roles=roles | {"pg_maintain"}, extension=True))
    assert status(with_maintain, "maintenance") == "ok"


def test_postgres_createrole_enables_access_write_only() -> None:
    """CREATEROLE libera criar usuários, mas não ligar logs."""
    report = pg(PgFake(createrole=True))
    assert status(report, "access.write") == "ok"
    assert status(report, "config") == "blocked"


def test_postgres_failing_check_becomes_unknown_and_does_not_block() -> None:
    """Verificação com erro vira None; as outras seguem e nada é bloqueado por ela."""
    report = pg(PgFake(roles={"pg_monitor"}, extension=True, fail={"pg_read_all_stats"}))
    assert report["checks"]["pg_read_all_stats"] is None
    assert report["checks"]["pg_monitor"] is True
    assert status(report, "clients") == "ok"
    assert report["features"]["clients"]["unknown"] == ["pg_read_all_stats"]
    assert report["features"]["clients"]["missing"] == []


def test_postgres_unknown_superuser_does_not_block_alternatives() -> None:
    """Sem saber se é superusuário, a ação com alternativa não é bloqueada."""
    report = pg(PgFake(fail={"rolsuper"}))
    assert report["checks"]["superuser"] is None
    assert report["checks"]["createrole"] is None
    assert status(report, "access.write") == "ok"
    assert report["features"]["access.write"]["unknown"] == ["superuser|createrole"]
    assert status(report, "config") == "ok"  # só desconhecida: não bloqueia
    assert report["level"] == "leitura"  # mas também não conta como atendida


def test_every_check_failing_gives_all_unknown_and_no_level() -> None:
    """Se nada pôde ser lido, o nível é None e nenhum recurso é bloqueado."""
    fail = {"rolsuper", "pg_has_role", "pg_extension"}
    report = pg(PgFake(fail=fail))
    assert set(report["checks"].values()) == {None}
    assert report["level"] is None
    assert {s["status"] for s in report["features"].values()} == {"ok"}


def test_connection_lost_is_not_swallowed() -> None:
    """Queda da conexão sobe, para a ponte desligar a conexão."""

    class Lost(PgFake):
        def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
            raise DbAccessError(ErrorKind.CONNECTION_LOST, "caiu")

    with pytest.raises(DbAccessError):
        pg(Lost())


def test_refuses_session_that_can_write() -> None:
    """A verificação só roda em sessão somente leitura."""
    session = PgFake()
    session.read_only = False
    with pytest.raises(NotReadOnlyError):
        pg(session)


def test_check_only_reads() -> None:
    """Só consultas de leitura."""
    session = PgFake()
    pg(session)
    assert all(q.lstrip().upper().startswith("SELECT") for q in session.sql)
    mysql = MyFake(MONITOR)
    my(mysql)
    assert all(q.upper().startswith(("SELECT", "SHOW")) for q in mysql.sql)


# --- MySQL ---------------------------------------------------------------------


def test_mysql_root_has_everything() -> None:
    """ALL PRIVILEGES WITH GRANT OPTION vale pelos privilégios que inclui."""
    report = my(MyFake(ROOT))
    assert report["level"] == "administracao"
    for name in ("process", "super", "connection_admin", "create_user", "grant_option", "insert"):
        assert report["checks"][name] is True, name
    assert {s["status"] for s in report["features"].values()} == {"ok"}


def test_mysql_read_only_user() -> None:
    """Só SELECT: nível leitura; abas de performance_schema bloqueadas."""
    report = my(MyFake(READER, denied=MY_SYSTEM))
    assert report["level"] == "leitura"
    assert report["checks"]["process"] is False
    assert report["checks"]["performance_schema_select"] is False
    assert (
        status(report, "tables-indexes") == "partial"
    )  # sem contadores de I/O do performance_schema
    assert status(report, "clients") == "blocked"
    assert report["features"]["clients"]["missing"] == ["performance_schema_select"]
    assert status(report, "locks") == "blocked"
    assert status(report, "users") == "blocked"
    assert status(report, "overview") == "partial"
    assert status(report, "sessions.kill") == "partial"
    assert status(report, "maintenance") == "blocked"


def test_mysql_monitoring_user() -> None:
    """PROCESS e SELECT nos schemas de sistema: nível monitoramento."""
    report = my(MyFake(MONITOR))
    assert report["level"] == "monitoramento"
    assert status(report, "clients") == "ok"
    assert status(report, "locks") == "ok"
    assert status(report, "users") == "ok"
    assert status(report, "access-log") == "ok"  # a leitura de teste manda: mysql.general_log
    assert report["categories"]["operacao"]["missing"] == ["connection_admin", "insert", "index"]


def test_mysql_without_process_sessions_are_partial() -> None:
    """Sem PROCESS, Sessões mostra só as próprias."""
    grants = [g for g in MONITOR if "PROCESS" not in g]
    report = my(MyFake(grants))
    assert status(report, "clients") == "partial"
    assert report["features"]["clients"]["missing"] == ["process"]


def test_mysql_operator_user() -> None:
    """CONNECTION_ADMIN, INSERT e INDEX: nível operação; sem SUPER, config bloqueado."""
    report = my(MyFake(OPERATOR))
    assert report["level"] == "operacao"
    assert status(report, "sessions.kill") == "ok"
    assert status(report, "maintenance") == "ok"
    assert status(report, "config") == "blocked"
    assert status(report, "access.write") == "blocked"


def test_mysql_super_implies_connection_and_variables_admin() -> None:
    """SUPER vale por CONNECTION_ADMIN e SYSTEM_VARIABLES_ADMIN."""
    report = my(MyFake(["GRANT SUPER ON *.* TO `app`@`%`"], denied=MY_SYSTEM))
    assert report["checks"]["connection_admin"] is True
    assert report["checks"]["system_variables_admin"] is True
    assert status(report, "audit.rollout") == "ok"
    assert status(report, "sessions.kill") == "ok"


def test_mysql_active_roles_are_included() -> None:
    """Com papel ativo, usa SHOW GRANTS ... USING com os papéis."""
    session = MyFake(READER, role_grants=[*MONITOR, "GRANT `leitor`@`%` TO `app`@`%`"])
    report = my(session)
    assert any("USING `leitor`@`%`" in q for q in session.sql)
    assert report["checks"]["process"] is True


def test_mysql_test_read_beats_the_grant_text() -> None:
    """O resultado da leitura de teste manda nas verificações de tabela."""
    report = my(MyFake(MONITOR, denied={"sys"}))
    assert report["checks"]["sys_select"] is False
    allowed = my(MyFake(READER))  # GRANT não diz, mas a leitura funciona (ex.: acesso por papel)
    assert allowed["checks"]["performance_schema_select"] is True


def test_mysql_failing_checks_are_unknown_and_do_not_block() -> None:
    """SHOW GRANTS negado e tabela inexistente: desconhecidas, nada bloqueado."""
    session = MyFake([], fail_grants=True, missing={"sys.version"})
    report = my(session)
    assert report["checks"]["process"] is None
    assert report["checks"]["insert"] is None
    assert report["checks"]["sys_select"] is None
    assert report["checks"]["performance_schema_select"] is True
    assert status(report, "maintenance") == "ok"
    assert report["features"]["maintenance"]["unknown"] == ["insert", "index"]
    assert status(report, "locks") == "ok"
    assert report["features"]["locks"]["unknown"] == ["sys_select", "process"]


def test_parse_grants_handles_all_forms() -> None:
    """Parse de SHOW GRANTS: global, schema com escape, colunas e papéis."""
    glob, schemas = parse_grants(
        [
            "GRANT SELECT, CREATE USER ON *.* TO `u`@`%` WITH GRANT OPTION",
            "GRANT ALL PRIVILEGES ON `meu\\_banco`.* TO `u`@`%`",
            "GRANT SELECT (id, nome), INSERT ON `loja`.`pedido` TO `u`@`%`",
            "GRANT `papel`@`%` TO `u`@`%`",
            "GRANT EXECUTE ON PROCEDURE `loja`.`p` TO `u`@`%`",
        ]
    )
    assert glob.names == {"select", "create_user"}
    assert glob.grant_option
    assert schemas["meu_banco"].all
    assert schemas["loja"].names == {"select", "insert"}


# --- ponte ---------------------------------------------------------------------------

FORM: dict[str, Any] = {
    "name": "Local PG",
    "engine": "postgresql",
    "host": "localhost",
    "port": 5432,
    "username": "app",
    "database": "loja",
}


def test_bridge_catalog_needs_no_connection() -> None:
    """privileges.catalog devolve o catálogo do motor sem conexão."""
    res = BridgeApi().call("privileges.catalog", {"engine": "mysql"})
    assert res["ok"] is True
    assert res["result"]["engine"] == "mysql"
    assert [c["id"] for c in res["result"]["categories"]][-1] == "administracao"
    bad = BridgeApi().call("privileges.catalog", {"engine": "oracle"})
    assert bad["ok"] is False


def test_bridge_check_uses_a_read_only_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """privileges.check lê na sessão só leitura da conexão e fecha a sessão."""
    session = PgFake(roles={"pg_monitor"}, extension=True)
    closed: list[bool] = []
    session.close = lambda: closed.append(True)  # type: ignore[method-assign]
    opened: list[Any] = []

    def fake_open(params: Any) -> PgFake:
        opened.append(params)
        return session

    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", fake_open)
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    res = api.call("privileges.check", {"id": cid})
    assert res["ok"] is True, res
    assert opened[0].read_only is True
    assert closed == [True]
    assert res["result"]["report"]["level"] == "monitoramento"
    assert res["result"]["version"]["major"] == 17
    assert res["result"]["connection"]["id"] == cid


def test_bridge_connections_test_returns_privileges(monkeypatch: pytest.MonkeyPatch) -> None:
    """connections.test devolve o relatório do usuário testado e fecha a sessão."""
    session = PgFake(roles={"pg_monitor"}, extension=True)
    closed: list[bool] = []
    session.close = lambda: closed.append(True)  # type: ignore[method-assign]
    monkeypatch.setattr("dbcheckup.bridge.commands.probe", lambda params: PG17)
    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", lambda params: session)
    res = BridgeApi().call("connections.test", {"connection": FORM, "password": "x"})
    assert res["ok"] is True, res
    assert res["result"]["privileges"]["level"] == "monitoramento"
    assert closed == [True]


def test_bridge_connections_test_survives_a_failing_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """Se a verificação falha como um todo, privileges é null e o teste segue ok."""

    class Lost(PgFake):
        def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
            raise DbAccessError(ErrorKind.CONNECTION_LOST, "caiu")

    monkeypatch.setattr("dbcheckup.bridge.commands.probe", lambda params: PG17)
    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", lambda params: Lost())
    res = BridgeApi().call("connections.test", {"connection": FORM, "password": "x"})
    assert res["ok"] is True
    assert res["result"]["privileges"] is None
    assert res["result"]["version"]["version"] == "17.12"

    def cannot_open(params: Any) -> PgFake:
        raise DbAccessError(ErrorKind.CONNECTION_FAILED, "x")

    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", cannot_open)
    res = BridgeApi().call("connections.test", {"connection": FORM, "password": "x"})
    assert res["ok"] is True
    assert res["result"]["privileges"] is None


def test_mysql_role_admin_check() -> None:
    """ROLE_ADMIN, SUPER ou WITH ADMIN OPTION deixam dar grupos; senão, falso."""
    base = "GRANT CREATE USER ON *.* TO `app`@`%` WITH GRANT OPTION"
    cases = [
        ([base], False),
        ([base, "GRANT `leitura`@`%` TO `app`@`%`"], False),
        ([base, "GRANT ROLE_ADMIN ON *.* TO `app`@`%`"], True),
        (["GRANT SUPER ON *.* TO `app`@`%`"], True),
        ([base, "GRANT `leitura`@`%` TO `app`@`%` WITH ADMIN OPTION"], True),
    ]
    for grants, expected in cases:
        assert my(MyFake(grants))["checks"]["role_admin"] is expected, grants
