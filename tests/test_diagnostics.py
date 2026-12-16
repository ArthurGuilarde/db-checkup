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
    parse_postgres_version,
)
from dbcheckup.diagnostics import NotReadOnlyError, RuleErrorCode, run_rules
from dbcheckup.diagnostics.executor import fill, format_value, matches, quote_ident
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
