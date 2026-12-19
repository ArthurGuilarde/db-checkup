"""Regras novas da área `clients` com sessão simulada: cada regra recebe linhas prontas e
o teste confere o achado, a severidade pelos limites, os textos PT/EN e a ligação com a coluna
Problemas da tela Clientes (o valor `pid` do achado).
"""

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
from dbcheckup.rules.package import builtin_dir, read_package_dir

BASE = ["pid", "user_name", "app", "client_addr", "database_name", "state", "query"]

# (id da regra, colunas extras, valores extras para cada nível, limites)
CASES: dict[str, tuple[list[str], dict[str, tuple[Any, ...]]]] = {
    "clients.long_active_transaction": (
        ["query_seconds", "xact_seconds"],
        {"below": (10, 100), "warning": (10, 400), "critical": (10, 2000)},
    ),
    "clients.blocking_or_blocked": (
        ["xact_seconds", "blocked_count", "blocker_count", "wait_seconds", "related_pids"],
        {
            "below": (50, 1, 0, 2, "8"),
            "warning": (50, 1, 0, 20, "8"),
            "critical": (50, 1, 2, 90, "8, 9"),
        },
    ),
    "clients.near_idle_timeout": (
        ["idle_seconds", "timeout_seconds", "used_percent", "xact_seconds"],
        {
            "below": (100, 1000, 10, 0),
            "warning": (850, 1000, 85, 0),
            "critical": (990, 1000, 99, 0),
        },
    ),
    "clients.large_transaction": (
        ["xact_seconds", "rows_modified", "rows_locked", "rows_max"],
        {
            "below": (30, 100, 200, 200),
            "warning": (30, 100, 60_000, 60_000),
            "critical": (30, 900_000, 10, 900_000),
        },
    ),
    "clients.metadata_lock_wait": (
        ["wait_seconds", "lock_mode", "locked_object", "blocking_pids", "xact_seconds"],
        {
            "below": (1, "SHARED_READ", "shop.orders", "7", 0),
            "warning": (30, "SHARED_READ", "shop.orders", "7", 0),
            "critical": (120, "SHARED_READ", "shop.orders", "7", 0),
        },
    ),
}
ENGINE_CASES = [("postgresql", rule) for rule in CASES if rule != "clients.large_transaction"] + [
    ("mysql", rule) for rule in CASES
]


def _rule(engine: str, action: str) -> dict[str, Any]:
    rules = read_package_dir(builtin_dir())["rules"]
    found: dict[str, Any] = next(r for r in rules if r["id"] == f"{engine}.{action}")
    return copy.deepcopy(found)


def _version(engine: str) -> ServerVersion:
    if engine == "postgresql":
        return parse_postgres_version(170012)
    return parse_mysql_version("8.4.13")


class FakeSession:
    def __init__(self, answer: QueryResult, version: ServerVersion) -> None:
        self.answer = answer
        self._version = version
        self.closed = False

    @property
    def server_version(self) -> ServerVersion:
        return self._version

    @property
    def read_only(self) -> bool:
        return True

    def close(self) -> None:
        self.closed = True

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
        return self.answer

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        return self.answer.rows


def _run(engine: str, action: str, level: str, **kwargs: Any) -> list[Any]:
    extra_cols, levels = CASES[action]
    head = (4242, "app", "billing", "10.0.0.5", "shop", "active", "UPDATE orders SET a = 1")
    row = head + levels[level]
    session = FakeSession(QueryResult(BASE + extra_cols, [row]), _version(engine))
    result = run_rules(session, [_rule(engine, action)], **kwargs)
    assert result["errors"] == []
    return list(result["findings"])


@pytest.mark.parametrize(("engine", "action"), ENGINE_CASES)
def test_rule_severity_follows_the_limits(engine: str, action: str) -> None:
    """cada regra só acusa acima do limite e sobe para crítica no limite crítico."""
    assert _run(engine, action, "below") == []
    assert [f["severity"] for f in _run(engine, action, "warning")] == ["warning"]
    assert [f["severity"] for f in _run(engine, action, "critical")] == ["critical"]


@pytest.mark.parametrize(("engine", "action"), ENGINE_CASES)
def test_finding_is_linked_to_the_session_by_pid(engine: str, action: str) -> None:
    """o achado carrega `pid`, que a coluna Problemas da tela Clientes usa."""
    found = _run(engine, action, "warning")[0]
    assert found["values"]["pid"] == "4242"
    assert found["rule_id"] == f"{engine}.{action}"
    assert "4242" in found["object"]


@pytest.mark.parametrize(("engine", "action"), ENGINE_CASES)
def test_texts_exist_in_both_languages(engine: str, action: str) -> None:
    """textos PT e EN, sem marcador solto."""
    pt = _run(engine, action, "warning", language="pt")[0]
    en = _run(engine, action, "warning", language="en")[0]
    for lang in (pt, en):
        assert lang["title"]
        assert lang["explanation"]
        assert lang["suggestion"]
        assert "{" not in lang["explanation"] + lang["suggestion"]
    assert pt["title"] != en["title"]
    assert "4242" in pt["explanation"]


@pytest.mark.parametrize(("engine", "action"), ENGINE_CASES)
def test_rule_limits_are_declared_and_user_adjustable(engine: str, action: str) -> None:
    """limites parametrizáveis: o achado informa os valores usados."""
    rule = _rule(engine, action)
    ids = {p["id"] for p in rule["params"]}
    assert ids
    found = _run(engine, action, "warning")[0]
    assert set(found["limits"]) == ids
    # limite do usuário muito alto: o mesmo valor deixa de ser achado
    huge = {p: 10_000_000 for p in ids}
    assert _run(engine, action, "warning", limits=huge) == []


def test_large_transaction_exists_only_for_mysql() -> None:
    """o PostgreSQL não expõe linhas por transação, então a regra é só do MySQL."""
    ids = {r["id"] for r in read_package_dir(builtin_dir())["rules"]}
    assert "mysql.clients.large_transaction" in ids
    assert "postgresql.clients.large_transaction" not in ids


def test_blocking_or_blocked_text_tells_both_sides() -> None:
    """a sessão aparece marcada como bloqueando N e bloqueada por M."""
    found = _run("postgresql", "clients.blocking_or_blocked", "critical", language="pt")[0]
    assert "bloqueia 1 sessão" in found["explanation"]
    assert "bloqueada por 2" in found["explanation"]
    assert "8, 9" in found["explanation"]


def test_lock_wait_critical_limit_is_shared_with_the_locks_area() -> None:
    """o limite crítico de espera é o mesmo `lock_wait_critical_seconds` das regras
    de bloqueios (mesma declaração, uma só configuração para o usuário)."""
    locks = _rule("mysql", "locks.row_lock_waits")
    clients = _rule("mysql", "clients.blocking_or_blocked")
    shared = next(p for p in clients["params"] if p["id"] == "lock_wait_critical_seconds")
    assert shared in locks["params"]


def test_idle_timeout_rules_ignore_sessions_without_timeout() -> None:
    """timeout 0 (desligado) não entra: a própria consulta filtra."""
    for engine in ("postgresql", "mysql"):
        sql = _rule(engine, "clients.near_idle_timeout")["query"]["sql"]
        assert "timeout_seconds > 0" in sql


def test_new_rules_ids_by_engine() -> None:
    ids = {r["id"] for r in read_package_dir(builtin_dir())["rules"]}
    for action in CASES:
        assert f"mysql.{action}" in ids
