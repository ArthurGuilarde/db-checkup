"""Executor de diagnóstico: roda a consulta de cada regra e transforma linhas em achados.

- A sessão recebida tem de ser somente leitura (ADR-008): o executor recusa outra.
- Cada consulta roda com o tempo limite da sessão (`statement_timeout` / `MAX_EXECUTION_TIME`).
- Uma regra que falha não impede as outras: o erro vai para `errors`, com código estável.
- Textos no idioma escolhido; `{coluna}` vira o valor da linha. O achado traz também o modelo
  (`*_template`) e os valores (`values`) para a interface mostrar os valores como nome técnico.
"""

from __future__ import annotations

import contextlib
import copy
import datetime as dt
import logging
import time
from collections.abc import Iterable, Mapping
from decimal import Decimal
from typing import Any, TypedDict

from dbcheckup.dbaccess import DbAccessError, ErrorKind, Session
from dbcheckup.dbaccess.base import STATEMENT_TIMEOUT_MS, ServerVersion
from dbcheckup.diagnostics import progress
from dbcheckup.rules.package import PLACEHOLDER_RE

log = logging.getLogger(__name__)

SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}
MAX_FINDINGS_PER_RULE = 500


class RuleErrorCode:
    COLUMNS_MISMATCH = "rule_columns_mismatch"
    CRITERIA_FAILED = "rule_criteria_failed"
    FAILED = "rule_failed"


class DocLink(TypedDict):
    url: str
    title: str


class FindingTexts(TypedDict):
    title: str
    explanation: str
    suggestion: str


class Finding(TypedDict):
    rule_id: str
    area: str
    severity: str
    object: str
    technical_term: str
    title: str
    explanation: str
    suggestion: str
    explanation_template: str
    suggestion_template: str
    values: dict[str, str]
    # modelos nos dois idiomas: a interface troca de idioma sem rodar o diagnóstico de novo
    templates: dict[str, FindingTexts]
    suggested_sql: str | None
    suggested_sql_kind: str | None
    docs: list[DocLink]
    # limites ajustáveis que a regra usou (id -> valor na unidade do usuário)
    limits: dict[str, float]


class RuleError(TypedDict):
    rule_id: str
    title: str
    code: str
    message: str
    detail: str


class RunResult(TypedDict):
    findings: list[Finding]
    errors: list[RuleError]
    rules_run: int
    duration_ms: int
    # a interface cancelou no meio: só as regras já rodadas entram
    cancelled: bool


class NotReadOnlyError(Exception):
    """Diagnóstico só roda em sessão somente leitura."""


def format_value(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Decimal):
        return format(value.normalize(), "f") if value == value.to_integral() else str(value)
    if isinstance(value, dt.datetime | dt.date | dt.time):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


def quote_ident(engine: str, name: str) -> str:
    if engine == "mysql":
        return "`" + name.replace("`", "``") + "`"
    return '"' + name.replace('"', '""') + '"'


def fill(template: str, values: Mapping[str, str], engine: str | None = None) -> str:
    def replace(match: Any) -> str:
        column, kind = match.group(1), match.group(2)
        value = str(values.get(column, match.group(0)))
        if kind == "ident" and engine and column in values:
            return quote_ident(engine, value)
        if engine:
            # valor solto num comando sugerido: aspas e barras não saem do texto entre aspas
            value = value.replace("'", "''")
            if engine == "mysql":
                value = value.replace("\\", "\\\\")
        return value

    return PLACEHOLDER_RE.sub(replace, template)


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float | Decimal):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _equal(actual: Any, expected: Any) -> bool:
    a, b = _number(actual), _number(expected)
    if a is not None and b is not None:
        return a == b
    if isinstance(expected, bool):
        return bool(actual) == expected if actual is not None else False
    return format_value(actual) == format_value(expected)


def _ordered(op: str, actual: Any, expected: Any) -> bool:
    a, b = _number(actual), _number(expected)
    if a is None or b is None:
        a_s, b_s = format_value(actual), format_value(expected)
        return {"gt": a_s > b_s, "gte": a_s >= b_s, "lt": a_s < b_s, "lte": a_s <= b_s}[op]
    return {"gt": a > b, "gte": a >= b, "lt": a < b, "lte": a <= b}[op]


def matches(row: Mapping[str, Any], condition: Mapping[str, Any]) -> bool:
    """Avalia uma condição da regra sobre uma linha. Comparações com NULL são falsas."""
    op = str(condition["op"])
    actual = row[condition["column"]]
    expected: Any = condition.get("value")
    if op in ("is_null", "not_null"):
        return (actual is None) == (op == "is_null")
    if actual is None:
        return False
    if op in ("in", "not_in"):
        found = any(_equal(actual, item) for item in list(expected))
        return found == (op == "in")
    if op in ("eq", "ne"):
        return _equal(actual, expected) == (op == "eq")
    return _ordered(op, actual, expected)


def all_match(row: Mapping[str, Any], conditions: Iterable[Mapping[str, Any]]) -> bool:
    return all(matches(row, c) for c in conditions)


def severity_of(rule: Mapping[str, Any], row: Mapping[str, Any]) -> str:
    for item in rule.get("severity_rules", []):
        if all_match(row, item["conditions"]):
            return str(item["severity"])
    return str(rule["severity"])


def resolve_limits(
    rule: Mapping[str, Any], limits: Mapping[str, float] | None
) -> tuple[dict[str, Any], dict[str, float]]:
    """Troca `param` das condições pelo valor do limite.

    O valor do usuário vem de `limits` (id -> valor na unidade dele) e vale `factor` vezes na
    unidade da coluna comparada. Sem valor do usuário, vale o padrão declarado em `params`.
    Devolve a regra com `value` nas condições e os limites usados (na unidade do usuário).
    """
    params = {p["id"]: p for p in rule.get("params", [])}
    used: dict[str, float] = {}
    out = copy.deepcopy(dict(rule))

    def fix(conditions: list[dict[str, Any]]) -> None:
        for cond in conditions:
            pid = cond.pop("param", None)
            if pid is None:
                continue
            param = params[pid]
            user_value = float((limits or {}).get(pid, param["default"]))
            used[pid] = user_value
            cond["value"] = user_value * float(param.get("factor", 1))

    fix(out["finding"].get("conditions", []))
    for item in out.get("severity_rules", []):
        fix(item["conditions"])
    return out, used


# Versões cuja documentação oficial existe no mesmo formato de endereço
_PG_DOC_VERSIONS = ("15", "16", "17", "18", "19")
_MYSQL_DOC_VERSIONS = ("8.0", "8.4", "9.7", "26.10")


def _doc_version(version: ServerVersion) -> str | None:
    """Versão da documentação do servidor conectado: "17" (PostgreSQL) ou "8.4" (MySQL)."""
    if version.product == "mariadb":
        return None
    if version.engine == "postgresql":
        return str(version.major)
    return f"{version.major}.{version.minor}"


def _target_key(value: str) -> tuple[int, ...]:
    return tuple(int(p) for p in value.split("."))


def doc_links(rule: Mapping[str, Any], doc_version: str | None) -> list[DocLink]:
    """Links da regra; apontam para a documentação da versão conectada.

    O pacote traz os links da PostgreSQL 17 (`/docs/17/`, título `PostgreSQL 17:`) e da MySQL 8.4
    (`/refman/8.4/`, título `MySQL 8.4:`). Conectado numa versão com documentação oficial
    (PostgreSQL 15 a 19; MySQL 8.0, 8.4, 9.7 e 26.10), a troca é feita no endereço e no título.
    Versões intermediárias (nearest) e regra cuja versão mínima é maior que a conectada mantêm
    os links do pacote. `doc_version` é "17" para PostgreSQL e "8.4" para MySQL.
    """
    links: list[DocLink] = [
        {"url": d["url"], "title": d.get("title", d["url"])} for d in rule["docs"]
    ]
    if doc_version is None:
        return links
    if rule["engine"] == "postgresql":
        if doc_version not in _PG_DOC_VERSIONS:
            return links
        old_url, old_title = "/docs/17/", "PostgreSQL 17:"
        new_url, new_title = f"/docs/{doc_version}/", f"PostgreSQL {doc_version}:"
    else:
        if doc_version not in _MYSQL_DOC_VERSIONS:
            return links
        old_url, old_title = "/refman/8.4/", "MySQL 8.4:"
        new_url, new_title = f"/refman/{doc_version}/", f"MySQL {doc_version}:"
    low = rule.get("versions", {}).get("min")
    if (low is not None and _target_key(low) > _target_key(doc_version)) or old_url == new_url:
        return links
    return [
        {
            "url": d["url"].replace(old_url, new_url),
            "title": d["title"].replace(old_title, new_title),
        }
        for d in links
    ]


def _finding(
    rule: Mapping[str, Any],
    row: Mapping[str, Any],
    language: str,
    limits: Mapping[str, float] | None = None,
    doc_version: str | None = None,
) -> Finding:
    values = {k: format_value(v) for k, v in row.items()}
    explanation = rule["explanation"][language]
    suggestion = rule["suggestion"][language]
    sql = rule.get("suggested_sql")
    return {
        "rule_id": rule["id"],
        "area": rule["area"],
        "severity": severity_of(rule, row),
        "object": fill(rule["finding"]["object"], values),
        "technical_term": rule["technical_term"],
        "title": fill(rule["title"][language], values),
        "explanation": fill(explanation, values),
        "suggestion": fill(suggestion, values),
        "explanation_template": explanation,
        "suggestion_template": suggestion,
        "values": values,
        "templates": {
            lang: {
                "title": rule["title"][lang],
                "explanation": rule["explanation"][lang],
                "suggestion": rule["suggestion"][lang],
            }
            for lang in ("pt", "en")
        },
        "suggested_sql": fill(sql["sql"], values, rule["engine"]) if sql else None,
        "suggested_sql_kind": sql["kind"] if sql else None,
        "docs": doc_links(rule, doc_version),
        "limits": dict(limits or {}),
    }


class RuleFailedError(Exception):
    def __init__(self, code: str, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail


def run_rule(
    session: Session,
    rule: Mapping[str, Any],
    language: str,
    limits: Mapping[str, float] | None = None,
) -> list[Finding]:
    """Roda uma regra. Levanta `DbAccessError` ou `RuleFailedError` (com código).

    `limits` são os limites do usuário (id -> valor); o que faltar usa o padrão da regra.
    """
    rule, used = resolve_limits(rule, limits)
    version = session.server_version
    doc_version = _doc_version(version)
    result = session.query(rule["query"]["sql"])
    missing = [c for c in rule["query"]["columns"] if c not in result.columns]
    if missing:
        raise RuleFailedError(
            RuleErrorCode.COLUMNS_MISMATCH,
            "A consulta não devolveu as colunas que a regra declara.",
            f"faltam: {', '.join(missing)}; vieram: {', '.join(result.columns)}",
        )
    conditions = rule["finding"].get("conditions", [])
    findings: list[Finding] = []
    try:
        for row in result.dicts():
            if all_match(row, conditions):
                findings.append(_finding(rule, row, language, used, doc_version))
                if len(findings) >= MAX_FINDINGS_PER_RULE:
                    break
    except (KeyError, TypeError, ValueError) as exc:
        raise RuleFailedError(
            RuleErrorCode.CRITERIA_FAILED,
            "Não foi possível aplicar os critérios da regra.",
            f"{type(exc).__name__}: {exc}",
        ) from None
    return findings


def run_rules(
    session: Session,
    rules: Iterable[Mapping[str, Any]],
    *,
    language: str = "pt",
    limits: Mapping[str, float] | None = None,
) -> RunResult:
    """Roda as regras em ordem. Cada falha vira um item de `errors`; as demais seguem."""
    if not session.read_only:
        raise NotReadOnlyError("Diagnóstico só roda em sessão somente leitura.")
    lang = language if language in ("pt", "en") else "pt"
    start = time.monotonic()
    rule_list = list(rules)
    # tempo limite de cada regra; depois do diagnóstico a sessão volta ao padrão
    timeout_s = (limits or {}).get("rule_timeout_s")
    set_timeout = getattr(session, "set_statement_timeout", None)
    if timeout_s and set_timeout:
        set_timeout(int(timeout_s * 1000))
    try:
        return _run_all(session, rule_list, lang, limits, start)
    finally:
        if timeout_s and set_timeout:
            with contextlib.suppress(Exception):
                set_timeout(STATEMENT_TIMEOUT_MS)


def _run_all(
    session: Session,
    rule_list: list[Mapping[str, Any]],
    lang: str,
    limits: Mapping[str, float] | None,
    start: float,
) -> RunResult:
    findings: list[Finding] = []
    errors: list[RuleError] = []
    count = 0
    watcher = progress.current()
    if watcher:
        watcher.start_rules(len(rule_list))
    for rule in rule_list:
        if watcher and watcher.cancelled:
            break
        count += 1
        if watcher:
            watcher.begin_rule(rule)

        def error(code: str, message: str, detail: str, rule: Mapping[str, Any] = rule) -> None:
            errors.append(
                {
                    "rule_id": rule["id"],
                    "title": rule["title"][lang],
                    "code": code,
                    "message": message,
                    "detail": detail,
                }
            )

        try:
            findings.extend(run_rule(session, rule, lang, limits))
        except DbAccessError as exc:
            if exc.kind == ErrorKind.CONNECTION_LOST:
                # sem sessão, as próximas regras também falhariam: quem chamou trata a queda
                raise
            error(exc.kind, exc.message, exc.detail)
        except RuleFailedError as exc:
            error(exc.code, exc.message, exc.detail)
        except Exception as exc:
            log.exception("regra %s falhou", rule["id"])
            error(RuleErrorCode.FAILED, "A regra falhou.", f"{type(exc).__name__}: {exc}")
        if watcher:
            watcher.end_rule()
    findings.sort(key=lambda f: (SEVERITY_ORDER.get(f["severity"], 9), f["rule_id"], f["object"]))
    return {
        "findings": findings,
        "errors": errors,
        "rules_run": count,
        "duration_ms": int((time.monotonic() - start) * 1000),
        "cancelled": bool(watcher and watcher.cancelled),
    }
