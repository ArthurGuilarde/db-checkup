"""Regras de prontidão de auditoria: cobertura do pacote e achados com linhas simuladas."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from dbcheckup.dbaccess import (
    QueryResult,
    ServerVersion,
    parse_mysql_version,
    parse_postgres_version,
)
from dbcheckup.diagnostics import run_rules
from dbcheckup.rules.package import (
    builtin_dir,
    read_package_dir,
    validate_package,
)

QUESTIONS = {"who", "when", "where", "what", "result"}
NAMES = (
    "shared_accounts",
    "clock_timezone",
    "application_name_missing",
    "server_audit_missing",
    "tables_without_trigger",
)


@pytest.fixture(scope="module")
def package() -> dict[str, Any]:
    return read_package_dir(builtin_dir())


def audit_rules(package: dict[str, Any]) -> list[dict[str, Any]]:
    return [r for r in package["rules"] if r["area"] == "audit"]


def rule_of(package: dict[str, Any], rule_id: str) -> dict[str, Any]:
    return copy.deepcopy(next(r for r in package["rules"] if r["id"] == rule_id))


class FakeSession:
    def __init__(self, version: ServerVersion, result: QueryResult) -> None:
        self._version = version
        self._result = result

    @property
    def server_version(self) -> ServerVersion:
        return self._version

    @property
    def read_only(self) -> bool:
        return True

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
        return self._result


def run(rule: dict[str, Any], columns: list[str], *rows: tuple[Any, ...], lang: str = "pt") -> Any:
    version = (
        parse_postgres_version(170012)
        if rule["engine"] == "postgresql"
        else parse_mysql_version("8.4.13")
    )
    session = FakeSession(version, QueryResult(columns, list(rows)))
    return run_rules(session, [rule], language=lang)  # type: ignore[arg-type]


# --- as cinco coberturas, nos dois bancos ----------------------------------------


def test_each_check_exists_for_both_engines(package: dict[str, Any]) -> None:
    """Contas, relógio/fuso, aplicação, auditoria do servidor e triggers, PG e MySQL."""
    ids = {r["id"] for r in audit_rules(package)}
    assert ids == {f"{engine}.audit.{name}" for engine in ("postgresql", "mysql") for name in NAMES}


def test_package_with_audit_rules_is_valid(package: dict[str, Any]) -> None:
    """Schema aceita a área audit e audit_questions."""
    validate_package(package)


def test_mysql_rules_cover_80_to_2610(package: dict[str, Any]) -> None:
    """As regras de MySQL valem de 8.0 a 26.10."""
    for rule in audit_rules(package):
        if rule["engine"] == "mysql":
            assert rule["versions"] == {"min": "8.0", "max": "26.10"}, rule["id"]


# --- cada regra diz a pergunta que responde e o que fazer -----------------------


def test_every_rule_declares_question_and_action(package: dict[str, Any]) -> None:
    """audit_questions preenchido e sugestão do que fazer."""
    expected = {
        "shared_accounts": {"who"},
        "clock_timezone": {"when"},
        "application_name_missing": {"where"},
        "server_audit_missing": {"what", "result"},
        "tables_without_trigger": {"what"},
    }
    for rule in audit_rules(package):
        name = rule["id"].split(".")[2]
        assert set(rule["audit_questions"]) == expected[name], rule["id"]
        assert set(rule["audit_questions"]) <= QUESTIONS
        assert len(rule["suggestion"]["pt"]) > 40


def test_schema_rejects_unknown_question(package: dict[str, Any]) -> None:
    """Pergunta fora das cinco é recusada."""
    bad = copy.deepcopy(package)
    next(r for r in bad["rules"] if r["area"] == "audit")["audit_questions"] = ["why"]
    with pytest.raises(Exception, match="is not one of"):
        validate_package(bad)


def test_schema_rejects_empty_questions(package: dict[str, Any]) -> None:
    """Lista vazia de perguntas é recusada."""
    bad = copy.deepcopy(package)
    next(r for r in bad["rules"] if r["area"] == "audit")["audit_questions"] = []
    with pytest.raises(Exception, match=r"non-empty|too short"):
        validate_package(bad)


# --- textos PT/EN e um teste por regra --------------------------------------------


def test_texts_differ_between_languages(package: dict[str, Any]) -> None:
    """PT e EN preenchidos e diferentes."""
    for rule in audit_rules(package):
        for field in ("title", "explanation", "suggestion"):
            assert rule[field]["pt"] != rule[field]["en"], (rule["id"], field)


@pytest.mark.parametrize("engine", ["postgresql", "mysql"])
def test_shared_accounts_flags_account(package: dict[str, Any], engine: str) -> None:
    """Conta genérica vira achado e o texto sai nos dois idiomas."""
    rule = rule_of(package, f"{engine}.audit.shared_accounts")
    cols = list(rule["query"]["columns"])
    for lang, word in (("pt", "sessão"), ("en", "session")):
        result = run(rule, cols, ("admin", 4, 3), lang=lang)
        [finding] = result["findings"]
        assert finding["object"] == "admin"
        assert word in finding["explanation"]
        assert "{" not in finding["explanation"]
    assert run(rule, cols)["findings"] == []


def test_pg_clock_flags_only_when_zones_differ(package: dict[str, Any]) -> None:
    """PostgreSQL só reclama quando TimeZone e log_timezone diferem."""
    rule = rule_of(package, "postgresql.audit.clock_timezone")
    cols = rule["query"]["columns"]
    differ = run(rule, cols, ("America/Sao_Paulo", "UTC", "2026-12-17 20:00:00", "different"))
    assert [f["object"] for f in differ["findings"]] == [
        "TimeZone = America/Sao_Paulo, log_timezone = UTC"
    ]
    assert run(rule, cols, ("UTC", "UTC", "2026-12-17 20:00:00", "equal"))["findings"] == []


@pytest.mark.parametrize(
    ("state", "flagged"), [("local_system", True), ("different", True), ("ok", False)]
)
def test_mysql_clock_states(package: dict[str, Any], state: str, flagged: bool) -> None:
    """MySQL reclama de fuso local do sistema e de log em UTC com sessão fora dele."""
    rule = rule_of(package, "mysql.audit.clock_timezone")
    row = ("SYSTEM", "-03", "UTC", "2026-12-17 20:00:00", state)
    assert bool(run(rule, rule["query"]["columns"], row)["findings"]) is flagged


@pytest.mark.parametrize("engine", ["postgresql", "mysql"])
def test_application_missing_flags_group(package: dict[str, Any], engine: str) -> None:
    """Sessões sem nome de aplicação viram achado por conta e origem."""
    rule = rule_of(package, f"{engine}.audit.application_name_missing")
    result = run(rule, rule["query"]["columns"], ("app", "10.0.0.7", 2))
    assert [f["object"] for f in result["findings"]] == ["app @ 10.0.0.7"]


@pytest.mark.parametrize(
    ("state", "flagged"), [("not_loaded", True), ("not_configured", True), ("ok", False)]
)
def test_pgaudit_states(package: dict[str, Any], state: str, flagged: bool) -> None:
    """Pgaudit fora do preload ou sem pgaudit.log é achado; configurado não é."""
    rule = rule_of(package, "postgresql.audit.server_audit_missing")
    assert (
        bool(run(rule, rule["query"]["columns"], (state, "pg_stat_statements", ""))["findings"])
        is flagged
    )


@pytest.mark.parametrize(
    ("state", "flagged"), [("not_installed", True), ("not_configured", True), ("ok", False)]
)
def test_mysql_audit_states(package: dict[str, Any], state: str, flagged: bool) -> None:
    """Sem plugin/componente de auditoria, ou com política NONE, é achado."""
    rule = rule_of(package, "mysql.audit.server_audit_missing")
    row = (0, 0, "", state)
    assert bool(run(rule, rule["query"]["columns"], row)["findings"]) is flagged


@pytest.mark.parametrize("engine", ["postgresql", "mysql"])
def test_tables_without_trigger_lists_each_table(package: dict[str, Any], engine: str) -> None:
    """Cada tabela sem trigger vira um achado informativo."""
    rule = rule_of(package, f"{engine}.audit.tables_without_trigger")
    result = run(
        rule, rule["query"]["columns"], ("shop", "orders", 20000), ("shop", "audit_log", 10)
    )
    assert sorted(f["object"] for f in result["findings"]) == ["shop.audit_log", "shop.orders"]
    assert {f["severity"] for f in result["findings"]} == {"info"}
