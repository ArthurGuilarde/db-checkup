"""Progresso e cancelamento do diagnóstico: protocolo entre a interface e o executor."""

from __future__ import annotations

from typing import Any

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.dbaccess import QueryResult
from dbcheckup.diagnostics import progress, run_rules
from dbcheckup.limits import app_params
from dbcheckup.limits.catalog import RULE_TIMEOUT_S
from test_diagnostics import FakeSession, builtin_rule


def rules_and_session(count: int = 3) -> tuple[list[dict[str, Any]], FakeSession]:
    rule = builtin_rule()
    rules = []
    answers: dict[str, QueryResult | Exception] = {}
    for n in range(count):
        copy = {**rule, "id": f"postgresql.test.rule{n}"}
        copy["query"] = {**rule["query"], "sql": f"{rule['query']['sql']} /* {n} */"}
        rules.append(copy)
        answers[copy["query"]["sql"]] = QueryResult(rule["query"]["columns"], [])
    return rules, FakeSession(answers)


def test_progress_counts_rules_and_names_the_running_one() -> None:
    """Total, feitas, % e a regra em execução (título e termo técnico)."""
    rules, session = rules_and_session(3)
    seen: list[progress.ProgressInfo] = []
    original = session.query

    def spy(sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
        info = progress.get("run-a")
        assert info is not None
        seen.append(info)
        return original(sql, params)

    session.query = spy  # type: ignore[method-assign]
    with progress.track("run-a"):
        result = run_rules(session, rules)
    assert [(i["done"], i["total"], i["percent"]) for i in seen] == [
        (0, 3, 0),
        (1, 3, 33),
        (2, 3, 66),
    ]
    assert seen[0]["rule_id"] == "postgresql.test.rule0"
    assert seen[0]["title"] is not None
    assert seen[0]["technical_term"]
    final = progress.get("run-a")
    assert final is not None
    assert (final["finished"], final["percent"], final["rule_id"]) == (True, 100, None)
    assert result["rules_run"] == 3
    assert result["cancelled"] is False


def test_cancel_stops_before_the_next_rule_and_keeps_what_ran() -> None:
    """Cancelar para antes da próxima regra e o resultado traz o que já rodou."""
    rules, session = rules_and_session(4)
    original = session.query

    def cancelling(sql: str, params: tuple[Any, ...] = ()) -> QueryResult:
        if not session.queries:  # durante a 1ª regra
            assert progress.cancel("run-b") is True
        return original(sql, params)

    session.query = cancelling  # type: ignore[method-assign]
    with progress.track("run-b"):
        result = run_rules(session, rules)
    assert result["cancelled"] is True
    assert result["rules_run"] == 1
    info = progress.get("run-b")
    assert info is not None
    assert info["cancelled"] is True
    assert info["finished"] is True
    # depois de terminar não dá mais para cancelar
    assert progress.cancel("run-b") is False
    assert progress.cancel("nao-existe") is False


def test_rule_error_does_not_stop_the_others_and_still_counts() -> None:
    """Erro numa regra aparece em errors e as demais seguem."""
    rules, session = rules_and_session(3)
    bad = rules[1]["query"]["sql"]
    session.answers[bad] = RuntimeError("boom")
    with progress.track("run-c"):
        result = run_rules(session, rules)
    assert [e["rule_id"] for e in result["errors"]] == ["postgresql.test.rule1"]
    info = progress.get("run-c")
    assert info is not None
    assert (info["done"], info["total"]) == (3, 3)


def test_without_run_id_nothing_is_tracked() -> None:
    rules, session = rules_and_session(2)
    assert progress.current() is None
    result = run_rules(session, rules)
    assert result["rules_run"] == 2
    assert progress.get("") is None


def test_bridge_strips_run_id_and_exposes_progress_commands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = BridgeApi()
    # run_id vai em qualquer comando e não atrapalha a validação dos parâmetros
    reply = api.call("app.info", {"run_id": "run-d"})
    assert reply["ok"] is True
    assert api.call("progress.get", {"run_id": "run-d"}) == {
        "ok": True,
        "result": reply_progress("run-d"),
    }
    assert api.call("progress.cancel", {"run_id": "run-d"}) == {"ok": True, "result": False}
    assert api.call("progress.get", {"run_id": "nunca"}) == {"ok": True, "result": None}


def reply_progress(run_id: str) -> progress.ProgressInfo | None:
    return progress.get(run_id)


def test_rule_timeout_is_applied_and_restored() -> None:
    """O limite por regra vai à sessão durante o diagnóstico e o padrão volta no fim."""
    rules, session = rules_and_session(2)
    calls: list[int] = []
    session.set_statement_timeout = calls.append  # type: ignore[attr-defined]
    run_rules(session, rules, limits={"rule_timeout_s": 7})
    assert calls == [7000, 15000]


def test_rule_timeout_error_is_per_rule() -> None:
    """Estouro de tempo numa regra vira erro dela; as outras seguem."""
    rules, session = rules_and_session(3)
    session.answers[rules[0]["query"]["sql"]] = TimeoutError("canceling statement")
    result = run_rules(session, rules, limits={"rule_timeout_s": 1})
    assert [e["rule_id"] for e in result["errors"]] == ["postgresql.test.rule0"]
    assert len(session.queries) == 3


def test_rule_timeout_is_a_limit() -> None:
    """O limite aparece em Configurações (grupo desempenho)."""
    param = next(p for p in app_params() if p["id"] == RULE_TIMEOUT_S)
    assert param["group"] == "performance"
    assert param["default"] == 15


def _create_connection(api: BridgeApi) -> int:
    res = api.call(
        "connections.create",
        {
            "connection": {
                "name": "rel",
                "engine": "postgresql",
                "host": "127.0.0.1",
                "port": 5432,
                "username": "u",
                "database": "d",
            },
            "password": "p",
        },
    )
    return int(res["result"]["id"])


def test_report_build_reports_stages_and_can_be_cancelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Etapa lida pelo progresso; cancelado na leitura não monta relatório."""
    from dbcheckup.bridge import commands  # noqa: PLC0415

    api = BridgeApi()
    conn = _create_connection(api)
    stages: list[str | None] = []

    def fake_read(tab: str, id: int, password: str | None) -> dict[str, Any]:
        info = progress.get("run-r")
        stages.append(info["stage"] if info else None)
        return {"language": "pt", "findings": [], "errors": []}

    monkeypatch.setattr(commands, "_read_tab", fake_read)
    ok = api.call("report.build", {"id": conn, "tab": "overview", "run_id": "run-r"})["result"]
    assert stages == ["read"]
    assert ok["cancelled"] is False
    assert ok["markdown"]
    info = progress.get("run-r")
    assert info is not None
    assert info["finished"] is True
    assert info["stage"] is None

    def cancelling_read(tab: str, id: int, password: str | None) -> dict[str, Any]:
        progress.cancel("run-c2")
        return {"language": "pt", "findings": [], "errors": []}

    monkeypatch.setattr(commands, "_read_tab", cancelling_read)
    res = api.call("report.build", {"id": conn, "tab": "overview", "run_id": "run-c2"})["result"]
    assert res["cancelled"] is True
    assert res["markdown"] == ""
