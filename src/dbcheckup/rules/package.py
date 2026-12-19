"""Formato do pacote de regras (ADR-007): ler, montar e validar.

Um pacote é um JSON `{"manifest": {...}, "rules": [...]}` que valida contra
`schema/rules-package.schema.json`. O pacote embutido no app fica em `builtin/` como pasta
(`manifest.json` + uma regra por arquivo em `rules/<id>.json`), mais fácil de escrever e revisar;
`read_package_dir()` junta tudo no mesmo formato do arquivo único que é distribuído como update.

Além do schema, `validate_package()` confere o que o JSON Schema não alcança: ids únicos,
faixa de versões coerente e coberta pelo manifesto, e que critérios e textos só usam colunas
declaradas pela consulta. Formato documentado em docs/rules/README.md.
"""

from __future__ import annotations

import json
import re
from functools import cache
from importlib import resources
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

FORMAT = 1
SCHEMA_FILE = "rules-package.schema.json"
LANGUAGES = ("pt", "en")
TEXT_FIELDS = ("title", "explanation", "suggestion")

# {coluna} nos textos; {coluna:ident} só no suggested_sql (identificador entre aspas do banco)
PLACEHOLDER_RE = re.compile(r"\{([a-z_][a-z0-9_]*)(?::(ident))?\}")


class InvalidPackageError(Exception):
    """Pacote que não segue o formato. `errors` traz cada problema numa linha legível."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("Pacote de regras inválido: " + "; ".join(errors[:5]))
        self.errors = errors


def parse_target(value: str) -> tuple[int, int]:
    """ "17" → (17, 0); "8.4" → (8, 4)."""
    major, _, minor = value.partition(".")
    return int(major), int(minor or 0)


def parse_version(value: str) -> tuple[int, int, int]:
    """Versão do pacote "1.2.3" → (1, 2, 3), para comparar qual é mais nova."""
    major, minor, patch = value.split(".")
    return int(major), int(minor), int(patch)


@cache
def load_schema() -> dict[str, Any]:
    text = resources.files("dbcheckup.rules").joinpath("schema", SCHEMA_FILE).read_text("utf-8")
    schema: dict[str, Any] = json.loads(text)
    return schema


@cache
def _validator() -> Draft202012Validator:
    return Draft202012Validator(load_schema())


def _where(path: Any) -> str:
    parts = [str(p) for p in path]
    return "/".join(parts) if parts else "(raiz)"


def schema_errors(doc: Any) -> list[str]:
    errors = sorted(_validator().iter_errors(doc), key=lambda e: list(map(str, e.absolute_path)))
    return [f"{_where(e.absolute_path)}: {e.message}" for e in errors]


def _rule_errors(index: int, rule: dict[str, Any], targets: set[tuple[str, str]]) -> list[str]:
    where = f"rules/{index} ({rule['id']})"
    errors: list[str] = []
    engine = rule["engine"]
    if not rule["id"].startswith(f"{engine}."):
        errors.append(f"{where}: o id precisa começar pelo banco ({engine}.)")
    low = parse_target(rule["versions"]["min"])
    high_raw = rule["versions"].get("max")
    high = parse_target(high_raw) if high_raw else None
    if high is not None and high < low:
        errors.append(f"{where}: versions.max é menor que versions.min")
    covered = [
        v
        for e, v in targets
        if e == engine and low <= parse_target(v) and (high is None or parse_target(v) <= high)
    ]
    if not covered:
        errors.append(f"{where}: nenhuma versão do manifesto (targets) cai na faixa da regra")

    columns = set(rule["query"]["columns"])
    used: list[tuple[str, str]] = []
    conditions = list(rule["finding"].get("conditions", []))
    for item in rule.get("severity_rules", []):
        conditions.extend(item["conditions"])
    used += [("condição", c["column"]) for c in conditions]
    used += [
        ("finding.object", m.group(1)) for m in PLACEHOLDER_RE.finditer(rule["finding"]["object"])
    ]
    for field in TEXT_FIELDS:
        for lang in LANGUAGES:
            for match in PLACEHOLDER_RE.finditer(rule[field][lang]):
                if match.group(2):
                    errors.append(f"{where}: {field}.{lang} não aceita {{coluna:ident}}")
                used.append((f"{field}.{lang}", match.group(1)))
    if "suggested_sql" in rule:
        used += [
            ("suggested_sql", m.group(1))
            for m in PLACEHOLDER_RE.finditer(rule["suggested_sql"]["sql"])
        ]
    errors += _param_errors(where, rule, conditions)
    errors += [
        f"{where}: {place} usa a coluna {column}, que não está em query.columns"
        for place, column in used
        if column not in columns
    ]
    return errors


def _param_errors(where: str, rule: dict[str, Any], conditions: list[dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    declared: dict[str, dict[str, Any]] = {}
    for param in rule.get("params", []):
        pid = param["id"]
        if pid in declared:
            errors.append(f"{where}: limite {pid} declarado mais de uma vez")
        declared[pid] = param
        low, high = param.get("min", 0), param.get("max", 1e12)
        if low > high or not low <= param["default"] <= high:
            errors.append(f"{where}: o padrão do limite {pid} fica fora de min e max")
    used = {c["param"] for c in conditions if "param" in c}
    errors += [
        f"{where}: a condição usa o limite {pid}, que a regra não declara em params"
        for pid in sorted(used - declared.keys())
    ]
    errors += [
        f"{where}: o limite {pid} é declarado em params mas nenhuma condição o usa"
        for pid in sorted(declared.keys() - used)
    ]
    return errors


def _shared_param_errors(rules: list[dict[str, Any]]) -> list[str]:
    """O mesmo id de limite em regras diferentes precisa ter a mesma declaração."""
    first: dict[str, tuple[str, dict[str, Any]]] = {}
    errors: list[str] = []
    for rule in rules:
        for param in rule.get("params", []):
            seen = first.setdefault(param["id"], (rule["id"], param))
            if seen[1] != param:
                errors.append(
                    f"limite {param['id']}: declarado diferente em {seen[0]} e em {rule['id']}"
                )
    return errors


def _hint_errors(hints: list[dict[str, Any]]) -> list[str]:
    """Dicas da aba Consultas: ids únicos e expressões que compilam."""
    errors: list[str] = []
    seen: set[str] = set()
    for index, hint in enumerate(hints):
        where = f"query_hints/{index} ({hint['id']})"
        if hint["id"] in seen:
            errors.append(f"{where}: id repetido")
        seen.add(hint["id"])
        try:
            re.compile(hint["match"])
        except re.error as error:
            errors.append(f"{where}: match não é uma expressão regular válida ({error})")
    return errors


def validate_package(doc: Any) -> dict[str, Any]:
    """Confere o pacote inteiro. Devolve o próprio pacote ou levanta `InvalidPackageError`."""
    errors = schema_errors(doc)
    if errors:
        raise InvalidPackageError(errors)
    targets = {(t["engine"], t["version"]) for t in doc["manifest"]["targets"]}
    seen: set[str] = set()
    for index, rule in enumerate(doc["rules"]):
        if rule["id"] in seen:
            errors.append(f"rules/{index}: id repetido ({rule['id']})")
        seen.add(rule["id"])
        errors += _rule_errors(index, rule, targets)
    errors += _shared_param_errors(doc["rules"])
    errors += _hint_errors(doc.get("query_hints", []))
    if errors:
        raise InvalidPackageError(errors)
    package: dict[str, Any] = doc
    return package


def read_package_dir(directory: Path) -> dict[str, Any]:
    """Junta `manifest.json` e `rules/*.json` (uma regra por arquivo, nome = id) num pacote."""
    manifest = json.loads((directory / "manifest.json").read_text("utf-8"))
    rules: list[Any] = []
    errors: list[str] = []
    for path in sorted((directory / "rules").glob("*.json")):
        rule = json.loads(path.read_text("utf-8"))
        if isinstance(rule, dict) and rule.get("id") != path.stem:
            errors.append(f"{path.name}: o nome do arquivo precisa ser o id da regra")
        rules.append(rule)
    if errors:
        raise InvalidPackageError(errors)
    package: dict[str, Any] = {"manifest": manifest, "rules": rules}
    hints_file = directory / "query_hints.json"
    if hints_file.exists():
        package["query_hints"] = json.loads(hints_file.read_text("utf-8"))
    return package


def builtin_dir() -> Path:
    """Pasta do pacote embutido (dentro do pacote Python; no executável, em _MEIPASS)."""
    return Path(str(resources.files("dbcheckup.rules").joinpath("builtin")))
