"""Tela de prontidão da auditoria: situação por pergunta, tabelas críticas e relatório."""

from __future__ import annotations

from typing import Any

import pytest

from dbcheckup.audit import CriticalTables, build_readiness_report, evaluate
from dbcheckup.bridge.api import BridgeApi
from dbcheckup.rules.package import builtin_dir, read_package_dir
from dbcheckup.settings import SettingsStore


@pytest.fixture(scope="module")
def rules() -> list[dict[str, Any]]:
    package = read_package_dir(builtin_dir())
    return [r for r in package["rules"] if r["area"] == "audit" and r["engine"] == "postgresql"]


def finding(rule_id: str, obj: str = "x", severity: str = "warning") -> dict[str, Any]:
    return {
        "rule_id": rule_id,
        "object": obj,
        "title": f"titulo {rule_id}",
        "suggestion": f"faça {rule_id}",
        "severity": severity,
    }


def state(result: Any) -> dict[str, str]:
    return {q["question"]: q["status"] for q in result["questions"]}


def test_all_five_questions_with_status_and_what_is_missing(rules: list[dict[str, Any]]) -> None:
    """Cinco perguntas, cada uma com situação e o que falta."""
    findings = [finding("postgresql.audit.shared_accounts", "app")]
    result = evaluate(rules, findings, [], ["public.t"])
    order = [q["question"] for q in result["questions"]]
    assert order == ["who", "when", "where", "what", "result"]
    assert state(result) == {
        "who": "fails",
        "when": "meets",
        "where": "meets",
        "what": "meets",
        "result": "meets",
    }
    who = result["questions"][0]
    assert who["missing"][0]["object"] == "app"
    assert who["missing"][0]["suggestion"].startswith("faça")
    assert result["questions"][1]["missing"] == []


def test_partial_when_only_some_rules_pass(rules: list[dict[str, Any]]) -> None:
    """ "o quê" tem a auditoria do servidor e os triggers; uma só falhando é parcial."""
    findings = [finding("postgresql.audit.server_audit_missing", "pgaudit (off)")]
    result = evaluate(rules, findings, [], ["public.t"])
    assert state(result)["what"] == "partial"
    assert state(result)["result"] == "fails"  # só a auditoria do servidor cobre o resultado


def test_all_rules_failing_is_does_not_meet(rules: list[dict[str, Any]]) -> None:
    """Nenhuma regra passando é "não atende"."""
    findings = [
        finding("postgresql.audit.server_audit_missing"),
        finding("postgresql.audit.tables_without_trigger", "public.t"),
    ]
    assert state(evaluate(rules, findings, [], ["public.t"]))["what"] == "fails"


def test_trigger_rule_only_counts_critical_tables(rules: list[dict[str, Any]]) -> None:
    """Só as tabelas críticas marcadas cobram trigger."""
    findings = [
        finding("postgresql.audit.tables_without_trigger", "public.log"),
        finding("postgresql.audit.tables_without_trigger", "public.pedidos"),
    ]
    result = evaluate(rules, findings, [], ["public.pedidos"])
    what = next(q for q in result["questions"] if q["question"] == "what")
    assert [m["object"] for m in what["missing"]] == ["public.pedidos"]
    assert result["critical_tables"] == ["public.pedidos"]


def test_without_critical_tables_the_screen_asks_to_mark_them(rules: list[dict[str, Any]]) -> None:
    """Sem tabela marcada, a regra de triggers pede a marcação, não passa em branco."""
    result = evaluate(rules, [finding("postgresql.audit.tables_without_trigger", "a.b")], [], [])
    what = next(q for q in result["questions"] if q["question"] == "what")
    assert [m["kind"] for m in what["missing"]] == ["mark_tables"]
    assert what["status"] != "meets"


def test_rule_that_could_not_run_is_not_counted_as_met(rules: list[dict[str, Any]]) -> None:
    """Regra que falhou na leitura aparece como pendência, não como atendida."""
    errors = [{"rule_id": "postgresql.audit.clock_timezone", "message": "sem permissão"}]
    result = evaluate(rules, [], errors, ["public.t"])
    when = next(q for q in result["questions"] if q["question"] == "when")
    assert when["status"] == "fails"
    assert when["missing"][0]["kind"] == "error"


def test_no_audit_rules_means_nothing_is_met() -> None:
    """Versão sem regras de auditoria não "atende" nenhuma pergunta."""
    result = evaluate([], [], [], [])
    assert set(state(result).values()) == {"fails"}


def test_critical_tables_are_remembered_per_connection(tmp_path: Any) -> None:
    """As tabelas críticas ficam no SQLite local, uma lista por conexão."""
    store = CriticalTables(SettingsStore())
    assert store.get(1) == []
    assert store.save(1, ["public.a", "public.b", "public.a"]) == ["public.a", "public.b"]
    store.save(2, ["x.y"])
    assert store.get(1) == ["public.a", "public.b"]
    assert CriticalTables(SettingsStore()).get(2) == ["x.y"]
    with pytest.raises(ValueError, match="inválida"):
        store.save(1, [""])


def test_bridge_saves_and_rejects_critical_tables() -> None:
    """audit.set_critical grava; formato inválido volta como erro de parâmetro."""
    api = BridgeApi()
    ok = api.call("audit.set_critical", {"id": 5, "tables": ["public.a"]})
    assert ok["ok"] is True
    assert ok["result"]["tables"] == ["public.a"]
    bad = api.call("audit.set_critical", {"id": 5, "tables": [3]})
    assert bad["ok"] is False
    assert bad["error"]["code"] == "invalid_params"


def test_report_has_markdown_and_printable_html(rules: list[dict[str, Any]]) -> None:
    """O resultado sai em .md e em HTML imprimível (PDF)."""
    findings = [finding("postgresql.audit.shared_accounts", "app")]
    result = evaluate(rules, findings, [], ["public.t"])
    out = build_readiness_report(
        {**result, "version": {"display": "PostgreSQL 17"}},
        {"name": "Meu banco"},
        "pt",
        "2026-12-17T21:00:00+00:00",
    )
    assert out["filename"].endswith(".md")
    assert "auditoria" in out["filename"]
    assert "Prontidão da auditoria" in out["markdown"]
    assert "| Quem | Não atende | 0/1 |" in out["markdown"]
    assert "app" in out["markdown"]
    assert "public.t" in out["markdown"]
    assert out["html"].startswith("<!DOCTYPE html>")
    assert "<table>" in out["html"]
    english = build_readiness_report(
        {**result, "version": {}}, {"name": "x"}, "en", "2026-12-17T21:00:00+00:00"
    )
    assert "Does not meet" in english["markdown"]
