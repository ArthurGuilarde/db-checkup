"""Executor de diagnóstico com resultados simulados."""

from __future__ import annotations

import copy
import datetime as dt
from decimal import Decimal
from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import (
    DbAccessError,
    ErrorKind,
    QueryResult,
    ServerVersion,
    parse_mysql_version,
    parse_postgres_version,
)
from dbcheckup.diagnostics import NotReadOnlyError, RuleErrorCode, run_rules
from dbcheckup.diagnostics.executor import doc_links, fill, format_value, matches, quote_ident
from dbcheckup.rules.package import builtin_dir, read_package_dir, validate_package

PG_RULE_ID = "postgresql.tables.no_primary_key"


def builtin_rule(rule_id: str = PG_RULE_ID) -> dict[str, Any]:
    rules = read_package_dir(builtin_dir())["rules"]
    rule: dict[str, Any] = copy.deepcopy(next(r for r in rules if r["id"] == rule_id))
    return rule


class FakeSession:
    """Sessão de mentira: cada SQL devolve o que estiver em `answers` (ou levanta)."""

    def __init__(
        self,
        answers: dict[str, QueryResult | Exception],
        *,
        read_only: bool = True,
        version: ServerVersion | None = None,
    ) -> None:
        self.answers = answers
        self._read_only = read_only
        self._version = version or parse_postgres_version(170012)
        self.queries: list[str] = []
        self.closed = False

    @property
    def server_version(self) -> ServerVersion:
        return self._version

    @property
    def read_only(self) -> bool:
        return self._read_only

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
        self.queries.append(sql)
        answer = self.answers[sql]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        return self.query(sql, params).rows

    def close(self) -> None:
        self.closed = True


def no_pk_rows(*rows: tuple[str, str, int]) -> QueryResult:
    return QueryResult(["table_schema", "table_name", "estimated_rows"], list(rows))


def test_rows_become_findings_in_the_chosen_language() -> None:
    rule = builtin_rule()
    session = FakeSession({rule["query"]["sql"]: no_pk_rows(("public", "audit_log", 10))})
    result = run_rules(session, [rule], language="en")
    assert result["errors"] == []
    assert result["rules_run"] == 1
    (finding,) = result["findings"]
    assert finding["object"] == "public.audit_log"
    assert finding["severity"] == "warning"
    assert finding["technical_term"] == "PRIMARY KEY"
    assert finding["explanation"].startswith("Table audit_log has no primary key")
    assert "{table_name}" in finding["explanation_template"]
    assert finding["templates"]["pt"]["title"] == "Tabela sem chave primária"
    assert finding["values"]["estimated_rows"] == "10"
    assert (
        finding["suggested_sql"] == 'ALTER TABLE "public"."audit_log" ADD PRIMARY KEY (<column>);'
    )
    assert finding["suggested_sql_kind"] == "intervention"
    assert finding["docs"][0]["url"].startswith("https://www.postgresql.org/docs/17/")


def test_portuguese_and_severity_rules_and_ordering() -> None:
    rule = builtin_rule()
    rows = no_pk_rows(("public", "b_small", 10), ("public", "a_big", 5_000_000))
    result = run_rules(FakeSession({rule["query"]["sql"]: rows}), [rule], language="pt")
    assert [(f["object"], f["severity"]) for f in result["findings"]] == [
        ("public.a_big", "critical"),
        ("public.b_small", "warning"),
    ]
    assert result["findings"][0]["explanation"].startswith("A tabela a_big não tem chave primária")


def test_conditions_filter_rows() -> None:
    rule = builtin_rule()
    rule["finding"]["conditions"] = [{"column": "estimated_rows", "op": "gt", "value": 100}]
    rows = no_pk_rows(("public", "small", 10), ("public", "big", 1000))
    result = run_rules(FakeSession({rule["query"]["sql"]: rows}), [rule])
    assert [f["object"] for f in result["findings"]] == ["public.big"]


def test_failing_rule_does_not_stop_the_others() -> None:
    broken = builtin_rule()
    broken["id"] = "postgresql.tables.broken"
    broken["query"]["sql"] = "SELECT broken"
    timeout = builtin_rule()
    timeout["id"] = "postgresql.tables.slow"
    timeout["query"]["sql"] = "SELECT slow"
    good = builtin_rule()
    session = FakeSession(
        {
            "SELECT broken": DbAccessError(ErrorKind.PERMISSION_DENIED, "permission denied"),
            "SELECT slow": DbAccessError(ErrorKind.TIMEOUT, "canceling statement"),
            good["query"]["sql"]: no_pk_rows(("public", "t", 1)),
        }
    )
    result = run_rules(session, [broken, timeout, good])
    assert result["rules_run"] == 3
    assert len(result["findings"]) == 1
    assert [(e["rule_id"], e["code"]) for e in result["errors"]] == [
        ("postgresql.tables.broken", ErrorKind.PERMISSION_DENIED),
        ("postgresql.tables.slow", ErrorKind.TIMEOUT),
    ]
    assert result["errors"][0]["detail"] == "permission denied"


def test_missing_columns_is_a_rule_error() -> None:
    rule = builtin_rule()
    session = FakeSession({rule["query"]["sql"]: QueryResult(["table_name"], [("x",)])})
    result = run_rules(session, [rule])
    assert result["findings"] == []
    assert result["errors"][0]["code"] == RuleErrorCode.COLUMNS_MISMATCH
    assert "table_schema" in result["errors"][0]["detail"]


def test_unexpected_error_is_caught() -> None:
    rule = builtin_rule()
    session = FakeSession({rule["query"]["sql"]: RuntimeError("boom")})
    result = run_rules(session, [rule])
    assert result["errors"][0]["code"] == RuleErrorCode.FAILED


def test_refuses_writable_session() -> None:
    with pytest.raises(NotReadOnlyError):
        run_rules(FakeSession({}, read_only=False), [builtin_rule()])


@pytest.mark.parametrize(
    ("value", "op", "expected", "result"),
    [
        (0, "eq", 0, True),
        (Decimal("0"), "eq", 0, True),
        ("5", "gt", 3, True),
        (5, "lte", 5, True),
        (None, "gt", 3, False),
        (None, "ne", 3, False),
        (None, "is_null", None, True),
        (1, "not_null", None, True),
        ("a", "in", ["a", "b"], True),
        ("c", "not_in", ["a", "b"], True),
        (True, "eq", True, True),
        ("abc", "lt", "abd", True),
    ],
)
def test_conditions(value: Any, op: str, expected: Any, result: bool) -> None:
    condition: dict[str, Any] = {"column": "c", "op": op}
    if op not in ("is_null", "not_null"):
        condition["value"] = expected
    assert matches({"c": value}, condition) is result


def test_format_and_fill() -> None:
    assert format_value(Decimal("10.500")) == "10.500"
    assert format_value(Decimal("1E+3")) == "1000"
    assert format_value(None) == "NULL"
    assert format_value(dt.date(2026, 12, 14)) == "2026-12-14"
    assert quote_ident("mysql", "a`b") == "`a``b`"
    assert quote_ident("postgresql", 'a"b') == '"a""b"'
    assert fill("{a}.{b:ident} {zz}", {"a": "x", "b": "y"}, "mysql") == "x.`y` {zz}"


# --- limites ajustáveis ----------------------------------------------------------


def severities(limits: dict[str, float] | None) -> list[tuple[str, str]]:
    rule = builtin_rule()
    rows = no_pk_rows(("public", "a", 5_000), ("public", "b", 50_000))
    session = FakeSession({rule["query"]["sql"]: rows})
    result = run_rules(session, [rule], language="pt", limits=limits)
    return [(f["object"], f["severity"]) for f in result["findings"]]


def test_default_limit_is_used_when_the_user_did_not_change_it() -> None:
    assert severities(None) == [("public.a", "warning"), ("public.b", "warning")]
    rule = builtin_rule()
    rows = no_pk_rows(("public", "a", 1_000_000))
    result = run_rules(FakeSession({rule["query"]["sql"]: rows}), [rule])
    assert result["findings"][0]["severity"] == "critical"
    assert result["findings"][0]["limits"] == {"large_table_rows": 1_000_000}


def test_user_limit_changes_the_finding_and_is_reported() -> None:
    result = severities({"large_table_rows": 10_000})
    assert result == [("public.b", "critical"), ("public.a", "warning")]
    rule = builtin_rule()
    rows = no_pk_rows(("public", "b", 50_000))
    found = run_rules(
        FakeSession({rule["query"]["sql"]: rows}), [rule], limits={"large_table_rows": 10_000}
    )
    assert found["findings"][0]["limits"] == {"large_table_rows": 10_000}


def test_limit_factor_converts_to_the_column_unit() -> None:
    rule = builtin_rule("mysql.tables.fragmented")
    columns = ["table_schema", "table_name", "storage_engine", "free_bytes"]
    columns += ["free_size", "used_size", "free_pct"]
    rows = QueryResult(
        columns, [("shop", "t", "InnoDB", 300 * 1024 * 1024, "300 MiB", "1 GiB", 25)]
    )
    answers: dict[str, QueryResult | Exception] = {rule["query"]["sql"]: rows}
    session = FakeSession(answers, version=parse_mysql_version("8.4.1"))
    assert len(run_rules(session, [rule])["findings"]) == 1
    # 400 MB de mínimo: 300 MB livres não passam mais
    assert run_rules(session, [rule], limits={"fragmentation_min_mb": 400})["findings"] == []


def test_stale_statistics_rule_suggests_analyze_and_respects_limits() -> None:
    rule = builtin_rule("mysql.tables.stale_statistics")
    columns = ["table_schema", "table_name", "estimated_rows", "last_update", "age_days"]
    columns += ["used_size"]
    rows = QueryResult(
        columns,
        [
            ("shop", "orders", 50_000, "2026-08-01 10:00", 120, "1 GiB"),
            ("shop", "tiny", 10, "2026-01-01 10:00", 300, "16 KiB"),
            ("shop", "fresh", 50_000, "2026-12-10 10:00", 5, "1 GiB"),
        ],
    )
    session = FakeSession({rule["query"]["sql"]: rows}, version=parse_mysql_version("8.4.1"))
    found = run_rules(session, [rule])["findings"]
    assert [f["object"] for f in found] == ["shop.orders"]  # pequena e recente ficam de fora
    assert found[0]["severity"] == "warning"  # 120 dias passam dos 90 do aviso
    assert found[0]["suggested_sql"] == "ANALYZE TABLE `shop`.`orders`;"
    assert found[0]["suggested_sql_kind"] == "intervention"
    loose = run_rules(session, [rule], limits={"stale_stats_min_rows": 0})["findings"]
    assert {f["object"] for f in loose} == {"shop.orders", "shop.tiny"}


def test_mysql_doc_links_follow_the_connected_version() -> None:
    """Conectado num 8.0 os links vão para a documentação 8.0; num 8.4, para a 8.4."""
    rule = builtin_rule("mysql.clients.idle_in_transaction")
    on_80 = doc_links(rule, "8.0")
    assert on_80
    assert all("/refman/8.0/" in d["url"] and "8.4" not in d["url"] for d in on_80)
    assert all(d["title"].startswith("MySQL 8.0:") for d in on_80)
    assert all("/refman/8.4/" in d["url"] for d in doc_links(rule, "8.4"))
    # regra só da 8.4: mantém os links dela, mesmo com um 8.0 conectado
    only_84 = {**rule, "versions": {"min": "8.4", "max": "8.4"}}
    assert doc_links(only_84, "8.0") == doc_links(only_84, "8.4")
    # sem versão conectada, os links do pacote ficam como estão
    pg = builtin_rule()
    assert doc_links(pg, None) == [{"url": d["url"], "title": d["title"]} for d in pg["docs"]]


@pytest.mark.parametrize("version", ["8.0", "8.4", "9.7", "26.10"])
def test_mysql_doc_links_point_to_each_supported_version(version: str) -> None:
    """Os links vão para /refman/<versão>/ do servidor conectado."""
    rule = builtin_rule("mysql.clients.idle_in_transaction")
    links = doc_links(rule, version)
    assert links
    assert all(f"/refman/{version}/" in d["url"] for d in links)
    assert all(d["title"].startswith(f"MySQL {version}:") for d in links)


def test_mysql_doc_links_keep_package_links_for_in_between_versions() -> None:
    """Versão intermediária (nearest, ex.: 9.3) mantém os links do pacote."""
    rule = builtin_rule("mysql.clients.idle_in_transaction")
    assert doc_links(rule, "9.3") == doc_links(rule, None)


@pytest.mark.parametrize("major", ["15", "16", "17", "18", "19"])
def test_postgres_doc_links_point_to_the_connected_major(major: str) -> None:
    """Os links vão para /docs/<principal>/ e o título traz a versão real."""
    rule = builtin_rule("postgresql.logs.connections_not_logged")
    links = doc_links(rule, major)
    assert links
    assert all(f"/docs/{major}/" in d["url"] for d in links)
    assert all(d["title"].startswith(f"PostgreSQL {major}:") for d in links)


def test_postgres_doc_links_keep_package_links_outside_supported_majors() -> None:
    rule = builtin_rule("postgresql.logs.connections_not_logged")
    assert doc_links(rule, "14") == doc_links(rule, None)
    # regra com versão mínima acima da conectada mantém os links dela
    newer = {**rule, "versions": {"min": "18", "max": "19"}}
    assert doc_links(newer, "16") == doc_links(newer, None)


def test_builtin_rules_are_valid_for_executor() -> None:
    validate_package(read_package_dir(builtin_dir()))


# --- ponte ----------------------------------------------------------------------------------------

FORM = {
    "name": "PG",
    "engine": "postgresql",
    "host": "localhost",
    "port": 5432,
    "username": "u",
    "database": "shop",
}


def test_bridge_runs_diagnostics_read_only(monkeypatch: pytest.MonkeyPatch) -> None:
    rule = builtin_rule()
    session = FakeSession({rule["query"]["sql"]: no_pk_rows(("public", "audit_log", 0))})
    opened: list[Any] = []

    def fake_open(params: Any) -> FakeSession:
        opened.append(params)
        return session

    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", fake_open)
    api = BridgeApi()
    api.call("settings.set_language", {"language": "en"})
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    res = api.call("diagnostics.run", {"id": cid, "area": "tables"})
    assert res["ok"] is True, res
    assert opened[0].read_only is True
    assert session.closed
    result = res["result"]
    assert result["rules"]["status"] == "exact"
    assert result["language"] == "en"
    assert [f["object"] for f in result["findings"]] == ["public.audit_log"]
    assert result["connection"]["server_version"] == "17.12"


def test_bridge_area_filter_and_unknown_area(monkeypatch: pytest.MonkeyPatch) -> None:
    session = FakeSession({})
    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", lambda _: session)
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    res = api.call("diagnostics.run", {"id": cid, "area": "replication"})
    assert res["result"]["rules_run"] == 0
    bad = api.call("diagnostics.run", {"id": cid, "area": "nope"})
    assert bad["error"]["code"] == "invalid_params"


def test_bridge_asks_password_and_explains_connection_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(_: Any) -> None:
        raise DbAccessError(ErrorKind.AUTH_FAILED, "password authentication failed")

    monkeypatch.setattr("dbcheckup.bridge.commands.open_session", fail)
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM})["result"]["id"]
    assert api.call("diagnostics.run", {"id": cid})["error"]["code"] == "password_required"
    res = api.call("diagnostics.run", {"id": cid, "password": "x"})
    assert res["error"]["code"] == "auth_failed"
