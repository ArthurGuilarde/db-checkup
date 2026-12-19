"""Situação de cada pergunta de auditoria a partir dos achados das regras da área `audit`.

As cinco perguntas (quem, quando, de onde, o quê, resultado) vêm do campo `audit_questions` das
regras. Uma pergunta *atende* quando todas as regras que a cobrem passam, *não atende*
quando nenhuma passa e fica *parcial* no meio. Sem acesso a banco: recebe o que já foi lido.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, Literal, TypedDict

from dbcheckup.settings import SettingsStore

QUESTIONS: tuple[str, ...] = ("who", "when", "where", "what", "result")
#: a regra que lista tabelas sem trigger só vale para as tabelas críticas marcadas pelo usuário
TABLES_RULE_SUFFIX = "audit.tables_without_trigger"
MAX_CRITICAL = 5000
_PREFIX = "audit.critical."

Status = Literal["meets", "partial", "fails"]


class Missing(TypedDict):
    rule_id: str
    #: "finding" (a regra achou algo), "error" (não leu) ou "mark_tables" (sem tabela crítica)
    kind: str
    object: str
    title: str
    suggestion: str
    severity: str


class QuestionState(TypedDict):
    question: str
    status: Status
    rules_total: int
    rules_ok: int
    missing: list[Missing]


class Readiness(TypedDict):
    questions: list[QuestionState]
    critical_tables: list[str]
    rules_run: int


class CriticalTables:
    """Tabelas críticas por conexão, lembradas na tabela `preferences` do SQLite local."""

    def __init__(self, settings: SettingsStore) -> None:
        self.settings = settings

    def _key(self, connection_id: int) -> str:
        return f"{_PREFIX}{int(connection_id)}"

    def get(self, connection_id: int) -> list[str]:
        value = self.settings.get(self._key(connection_id), [])
        if not isinstance(value, list):
            return []
        return [name for name in value if isinstance(name, str) and name]

    def save(self, connection_id: int, tables: list[Any]) -> list[str]:
        """Grava sem repetidos; levanta ValueError se algo estiver fora do formato."""
        if len(tables) > MAX_CRITICAL:
            raise ValueError(f"mais de {MAX_CRITICAL} tabelas")
        clean: list[str] = []
        for name in tables:
            if not isinstance(name, str) or not name:
                raise ValueError(f"tabela inválida: {name!r}")
            if name not in clean:
                clean.append(name)
        self.settings.set(self._key(connection_id), clean)
        return clean

    def delete(self, connection_id: int) -> None:
        self.settings.set(self._key(connection_id), [])


def _missing_from(finding: Mapping[str, Any]) -> Missing:
    return {
        "rule_id": finding["rule_id"],
        "kind": "finding",
        "object": finding["object"],
        "title": finding["title"],
        "suggestion": finding["suggestion"],
        "severity": finding["severity"],
    }


def _status(ok: int, total: int) -> Status:
    if total and ok == total:
        return "meets"
    return "fails" if ok == 0 else "partial"


def evaluate(
    rules: Iterable[Mapping[str, Any]],
    findings: Iterable[Mapping[str, Any]],
    errors: Iterable[Mapping[str, Any]],
    critical: Iterable[str],
    language: str = "pt",
) -> Readiness:
    """Cruza as regras de auditoria da versão com o que elas acharam e as tabelas críticas."""
    audit_rules = [r for r in rules if r.get("area") == "audit"]
    critical_set = list(dict.fromkeys(critical))
    critical_lookup = set(critical_set)
    by_rule: dict[str, list[Mapping[str, Any]]] = {}
    for finding in findings:
        by_rule.setdefault(finding["rule_id"], []).append(finding)
    failed_reading = {e["rule_id"]: e for e in errors}
    lang = language if language in ("pt", "en") else "pt"

    states: dict[str, QuestionState] = {
        q: {"question": q, "status": "fails", "rules_total": 0, "rules_ok": 0, "missing": []}
        for q in QUESTIONS
    }
    for rule in audit_rules:
        rule_id = rule["id"]
        is_tables = rule_id.endswith(TABLES_RULE_SUFFIX)
        found = by_rule.get(rule_id, [])
        if is_tables:
            found = [f for f in found if f["object"] in critical_lookup]
        for question in rule.get("audit_questions", []):
            state = states.get(question)
            if state is None:
                continue
            state["rules_total"] += 1
            if rule_id in failed_reading:
                err = failed_reading[rule_id]
                state["missing"].append(
                    {
                        "rule_id": rule_id,
                        "kind": "error",
                        "object": "",
                        "title": rule["title"][lang],
                        "suggestion": str(err.get("message", "")),
                        "severity": "warning",
                    }
                )
            elif is_tables and not critical_set:
                # sem tabela crítica marcada a regra não tem o que conferir: pede a marcação
                state["missing"].append(
                    {
                        "rule_id": rule_id,
                        "kind": "mark_tables",
                        "object": "",
                        "title": rule["title"][lang],
                        "suggestion": "",
                        "severity": "info",
                    }
                )
            elif found:
                state["missing"].extend(_missing_from(f) for f in found)
            else:
                state["rules_ok"] += 1
    for state in states.values():
        state["status"] = _status(state["rules_ok"], state["rules_total"])
    return {
        "questions": [states[q] for q in QUESTIONS],
        "critical_tables": critical_set,
        "rules_run": len(audit_rules),
    }
