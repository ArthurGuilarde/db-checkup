"""Declaração das intervenções e montagem do comando exato."""

from __future__ import annotations

import re
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict

ParamKind = Literal["int", "ident", "text"]
LANGUAGES = ("pt", "en")
_PLACEHOLDER = re.compile(r"\{([a-z_][a-z0-9_]*):(int|ident|text)\}")


class InterventionError(Exception):
    """Intervenção ou parâmetros inválidos (código estável, a ponte repassa)."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


@dataclass(frozen=True)
class Param:
    name: str
    kind: ParamKind


@dataclass(frozen=True)
class Intervention:
    id: str
    engine: Literal["postgresql", "mysql"]
    title: Mapping[str, str]
    description: Mapping[str, str]
    effect: Mapping[str, str]
    # comando com marcadores {nome:int|ident|text}; o valor entra já validado e com aspas do banco
    sql: str
    params: tuple[Param, ...] = ()
    docs: tuple[tuple[str, str], ...] = field(default=())
    # parâmetro (int) com o id de uma sessão do servidor: o app recusa as próprias sessões
    session_param: str | None = None
    # tempo limite próprio (ms) para manutenção demorada (DROP INDEX, VACUUM); None = o padrão
    timeout_ms: int | None = None
    # quando a mudança passa a valer (reload, reinício, só até reiniciar…), em pt e en
    applies: Mapping[str, str] | None = None

    def __post_init__(self) -> None:
        for name in ("title", "description", "effect", "applies"):
            texts = getattr(self, name)
            if texts is None and name == "applies":
                continue
            if any(not texts.get(lang) for lang in LANGUAGES):
                raise ValueError(f"{self.id}: {name} precisa de pt e en")
        declared = {p.name: p.kind for p in self.params}
        used = {m[0]: m[1] for m in _PLACEHOLDER.findall(self.sql)}
        if used != declared:
            raise ValueError(f"{self.id}: marcadores do comando {used} ≠ parâmetros {declared}")
        if self.session_param is not None and declared.get(self.session_param) != "int":
            raise ValueError(f"{self.id}: session_param precisa ser um parâmetro int")


class InterventionInfo(TypedDict):
    id: str
    engine: str
    title: dict[str, str]
    description: dict[str, str]
    effect: dict[str, str]
    sql_template: str
    params: list[dict[str, str]]
    docs: list[dict[str, str]]
    session_param: str | None
    applies: dict[str, str] | None


def info(item: Intervention) -> InterventionInfo:
    return {
        "id": item.id,
        "engine": item.engine,
        "title": dict(item.title),
        "description": dict(item.description),
        "effect": dict(item.effect),
        "sql_template": item.sql,
        "params": [{"name": p.name, "kind": p.kind} for p in item.params],
        "docs": [{"url": url, "title": title} for url, title in item.docs],
        "session_param": item.session_param,
        "applies": dict(item.applies) if item.applies else None,
    }


_lock = threading.Lock()
_registry: dict[str, Intervention] = {}


def register(item: Intervention) -> Intervention:
    with _lock:
        if item.id in _registry:
            raise ValueError(f"intervenção repetida: {item.id}")
        _registry[item.id] = item
    return item


def unregister(intervention_id: str) -> None:
    with _lock:
        _registry.pop(intervention_id, None)


def all_interventions(engine: str | None = None) -> list[Intervention]:
    with _lock:
        items = sorted(_registry.values(), key=lambda i: i.id)
    return [i for i in items if engine is None or i.engine == engine]


def get_intervention(intervention_id: str) -> Intervention:
    with _lock:
        item = _registry.get(intervention_id)
    if item is None:
        raise InterventionError(
            "intervention_not_found", f"Intervenção desconhecida: {intervention_id}"
        )
    return item


def _quote_ident(engine: str, name: str) -> str:
    if engine == "mysql":
        return "`" + name.replace("`", "``") + "`"
    return '"' + name.replace('"', '""') + '"'


def _quote_text(engine: str, value: str) -> str:
    escaped = value.replace("'", "''")
    if engine == "mysql":
        escaped = escaped.replace("\\", "\\\\")
    return "'" + escaped + "'"


def _value(engine: str, param: Param, raw: Any) -> str:
    if param.kind == "int":
        if isinstance(raw, bool) or not isinstance(raw, int | str):
            raise InterventionError("invalid_params", f"{param.name} precisa ser inteiro.")
        text = str(raw).strip()
        if not re.fullmatch(r"-?\d+", text):
            raise InterventionError("invalid_params", f"{param.name} precisa ser inteiro.")
        return str(int(text))
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        raise InterventionError("invalid_params", f"{param.name} precisa ser um texto.")
    return _quote_ident(engine, raw) if param.kind == "ident" else _quote_text(engine, raw)


STATEMENT_SEPARATOR = ";\n"


def render_statements(item: Intervention, params: Mapping[str, Any]) -> list[str]:
    """Os comandos, um por vez, na ordem em que rodam.

    Uma intervenção pode ter mais de um comando, separados por `;` + quebra de linha no `sql`
    (ex.: ALTER SYSTEM e depois pg_reload_conf, que não podem ir juntos numa transação). A
    separação é feita no modelo, antes dos valores entrarem.
    """
    rendered = render_sql(item, params)
    if STATEMENT_SEPARATOR not in item.sql:
        return [rendered]
    return [
        _render_one(item, part, params)
        for part in item.sql.split(STATEMENT_SEPARATOR)
        if part.strip()
    ]


def _render_one(item: Intervention, template: str, params: Mapping[str, Any]) -> str:
    kinds = {p.name: p for p in item.params}

    def replace(match: re.Match[str]) -> str:
        return _value(item.engine, kinds[match[1]], params[match[1]])

    return _PLACEHOLDER.sub(replace, template)


def render_sql(item: Intervention, params: Mapping[str, Any]) -> str:
    """O comando exato que vai rodar, com cada parâmetro validado e entre aspas do banco."""
    missing = [p.name for p in item.params if p.name not in params]
    extra = sorted(set(params) - {p.name for p in item.params})
    if missing or extra:
        raise InterventionError(
            "invalid_params",
            "Parâmetros da intervenção não batem com a declaração.",
            {"missing": missing, "unexpected": extra},
        )
    kinds = {p.name: p for p in item.params}

    def replace(match: re.Match[str]) -> str:
        return _value(item.engine, kinds[match[1]], params[match[1]])

    return _PLACEHOLDER.sub(replace, item.sql)
