"""Declaração das intervenções e montagem do comando exato."""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict

ParamKind = Literal[
    "int", "ident", "text", "secret", "privs", "ints", "flag", "tables", "switch", "accounts"
]
LANGUAGES = ("pt", "en")
_PLACEHOLDER = re.compile(
    r"\{([a-z_][a-z0-9_]*):(int|ident|text|secret|privs|flag|table|account)\}"
)
#: o que aparece no lugar de um parâmetro `secret` na prévia, no histórico e nos erros
MASK = "'***'"
MASK_PLAIN = "***"
MAX_SECRET_CHARS = 1000
#: quantos valores uma intervenção em lote aceita de uma vez
MAX_REPEAT_VALUES = 500
#: quantas tabelas uma intervenção em lote de permissões aceita de uma vez
MAX_REPEAT_TABLES = 2000
#: uma tabela do lote é um par [schema ou banco, tabela]
TABLE_PAIR = 2
#: parâmetro de lote → marcador que recebe um valor por vez no comando
REPEAT_KINDS = {"ints": "int", "tables": "table", "accounts": "account"}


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
    # `secret`: senha. Validada, mas só vira texto do banco na execução; antes disso
    # (prévia, histórico, erros) aparece sempre como '***' e o valor nunca é gravado
    kind: ParamKind
    # faixa aceita (só para `int`); fora dela o app recusa antes de montar o comando
    minimum: int | None = None
    maximum: int | None = None
    # só para `privs` (lista de permissões): as palavras aceitas; qualquer outra é recusada.
    # Para `flag`: o ÚNICO trecho de comando que entra quando o parâmetro é verdadeiro
    # (ex.: `" WITH GRANT OPTION"`); falso ou ausente não entra nada. O valor nunca é texto livre.
    # `tables`: lista de pares [schema ou banco, tabela], só em lote; no comando entra um
    # par por vez, como `{nome:table}`. `switch`: opcional, liga o `repeat_before`.
    # `accounts`: lista de pares [usuário, host] (host vazio no PostgreSQL), só em lote.
    choices: tuple[str, ...] = ()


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
    # limite do servidor que a intervenção muda: o app lê o valor antes e depois
    setting: str | None = None
    # limite por usuário que a intervenção muda: o app lê antes e depois da conta dos params
    user_setting: str | None = None
    # Nível das permissões que a intervenção muda: o app lê as permissões antes e depois
    grants: (
        Literal["global", "database", "schema", "table", "sequence", "all_tables", "default"] | None
    ) = None
    # Estado da conta que a intervenção muda: o app lê antes e depois e mostra a mudança
    # (`login`: ativo/inativo; `password_expiry`: validade da senha)
    user_state: Literal["login", "password_expiry"] | None = None
    # Inativa a conta: a prévia lista as sessões abertas dela, que a inativação não derruba
    warns_sessions: bool = False
    # Intervenção de grupo: só roda onde há grupos (MySQL 8.0+); o app confere antes
    needs_groups: bool = False
    # parâmetro com o nome do grupo a excluir: o app mostra membros e dependentes e, se o papel
    # possui objetos (PostgreSQL), recusa em vez de fazer DROP OWNED sozinho
    group_impact_param: str | None = None
    # intervenção em lote: o parâmetro `ints` com a lista de valores; o comando, escrito
    # com `{nome:int}`, roda uma vez por valor (um passo cada) e o histórico guarda todos.
    # Com um parâmetro `tables`, o comando usa `{nome:table}` e roda uma vez por tabela
    repeat_param: str | None = None
    # lote de tabelas: (parâmetro `switch`, comando com `{schema:ident}`) que roda antes,
    # uma vez por schema das tabelas, quando o parâmetro está ligado
    repeat_before: tuple[str, str] | None = None
    # num lote, um comando que falha (ex.: a sessão já tinha saído) não para os seguintes: o passo
    # Guarda o erro e o resultado diz quantos deram certo
    keep_going: bool = False
    # remove ou inativa contas do parâmetro `accounts`: o app recusa a da própria conexão
    # e as do sistema, e a prévia mostra o que existe em volta de cada uma
    account_guard: Literal["drop", "disable"] | None = None

    def _command_params(self) -> dict[str, str]:
        """Os marcadores que o comando precisa ter: num lote, o valor entra um por vez."""
        declared: dict[str, str] = {p.name: p.kind for p in self.params}
        switches = [name for name, kind in declared.items() if kind == "switch"]
        if switches != ([self.repeat_before[0]] if self.repeat_before else []):
            raise ValueError(f"{self.id}: parâmetro switch só existe para ligar o repeat_before")
        for name in switches:
            del declared[name]
        if self.repeat_param is not None:
            single = REPEAT_KINDS.get(declared.get(self.repeat_param, ""))
            if single is None:
                raise ValueError(
                    f"{self.id}: repeat_param precisa ser um parâmetro ints, tables ou accounts"
                )
            declared[self.repeat_param] = single
        if REPEAT_KINDS.keys() & set(declared.values()):
            raise ValueError(f"{self.id}: parâmetro ints, tables ou accounts só existe em lote")
        if self.account_guard is not None and "account" not in declared.values():
            raise ValueError(f"{self.id}: account_guard só existe com o parâmetro accounts")
        if self.repeat_before is not None and "table" not in declared.values():
            raise ValueError(f"{self.id}: repeat_before só existe em lote de tabelas")
        return declared

    def __post_init__(self) -> None:
        for name in ("title", "description", "effect", "applies"):
            texts = getattr(self, name)
            if texts is None and name == "applies":
                continue
            if any(not texts.get(lang) for lang in LANGUAGES):
                raise ValueError(f"{self.id}: {name} precisa de pt e en")
        declared = self._command_params()
        used = {m[0]: m[1] for m in _PLACEHOLDER.findall(self.sql)}
        if used != declared:
            raise ValueError(f"{self.id}: marcadores do comando {used} ≠ parâmetros {declared}")
        if self.group_impact_param is not None and self.group_impact_param not in declared:
            raise ValueError(f"{self.id}: group_impact_param precisa ser um parâmetro")
        if self.session_param is not None and declared.get(self.session_param) != "int":
            raise ValueError(f"{self.id}: session_param precisa ser um parâmetro int")
        for param in self.params:
            if param.kind == "privs" and not param.choices:
                raise ValueError(f"{self.id}: {param.name} (privs) precisa declarar choices")
            if param.kind == "flag" and len(param.choices) != 1:
                raise ValueError(f"{self.id}: {param.name} (flag) precisa de um só trecho")


class InterventionInfo(TypedDict):
    id: str
    engine: str
    title: dict[str, str]
    description: dict[str, str]
    effect: dict[str, str]
    sql_template: str
    params: list[dict[str, Any]]
    docs: list[dict[str, str]]
    session_param: str | None
    applies: dict[str, str] | None


def _param_info(param: Param) -> dict[str, Any]:
    found: dict[str, Any] = {"name": param.name, "kind": param.kind}
    if param.minimum is not None:
        found["minimum"] = param.minimum
    if param.maximum is not None:
        found["maximum"] = param.maximum
    if param.choices:
        found["choices"] = list(param.choices)
    return found


def info(item: Intervention) -> InterventionInfo:
    return {
        "id": item.id,
        "engine": item.engine,
        "title": dict(item.title),
        "description": dict(item.description),
        "effect": dict(item.effect),
        "sql_template": item.sql,
        "params": [_param_info(p) for p in item.params],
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


def _flag(param: Param, raw: Any) -> str:
    """ligado, o trecho fixo declarado; desligado ou ausente, nada."""
    if raw is None or raw is False or raw in ("", "false", "0"):
        return ""
    if raw is True or raw in ("true", "1"):
        return param.choices[0]
    raise InterventionError("invalid_params", f"{param.name} precisa ser verdadeiro ou falso.")


def _privileges(param: Param, raw: Any) -> str:
    """Lista de permissões (lista ou texto separado por vírgula), só com as palavras declaradas."""
    parts = raw.split(",") if isinstance(raw, str) else raw
    if not isinstance(parts, list | tuple) or not parts:
        raise InterventionError("invalid_params", f"{param.name} precisa ser uma lista.")
    allowed = {c.upper(): c for c in param.choices}
    chosen: list[str] = []
    for part in parts:
        word = " ".join(part.split()).upper() if isinstance(part, str) else ""
        if word not in allowed:
            raise InterventionError(
                "invalid_params",
                f"{param.name}: permissão não aceita aqui: {part!r}.",
                {"param": param.name, "choices": list(param.choices)},
            )
        if allowed[word] not in chosen:
            chosen.append(allowed[word])
    # `ALL` sozinho: misturar com outras palavras é erro de sintaxe nos dois bancos
    if len(chosen) > 1 and any(c.upper().startswith("ALL") for c in chosen):
        raise InterventionError(
            "invalid_params", f"{param.name}: ALL não se mistura com outras permissões."
        )
    return ", ".join(chosen)


def _quote_secret(engine: str, value: str) -> str:
    """Texto entre aspas do banco; no PostgreSQL a barra invertida vai em E'' para valer em
    qualquer `standard_conforming_strings`."""
    if engine == "postgresql" and "\\" in value:
        return "E'" + value.replace("\\", "\\\\").replace("'", "''") + "'"
    return _quote_text(engine, value)


def _check_secret(param: Param, raw: Any) -> str:
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        raise InterventionError("invalid_params", f"{param.name} precisa ser um texto.")
    if len(raw) > MAX_SECRET_CHARS:
        raise InterventionError(
            "invalid_params", f"{param.name} passa de {MAX_SECRET_CHARS} caracteres."
        )
    return raw


def _table_pair(param: Param, raw: Any) -> tuple[str, str]:
    """Uma tabela do lote: [schema ou banco, tabela], dois nomes preenchidos."""
    if (
        not isinstance(raw, list | tuple)
        or len(raw) != TABLE_PAIR
        or any(not isinstance(part, str) or not part or "\x00" in part for part in raw)
    ):
        raise InterventionError(
            "invalid_params", f"{param.name} precisa ser uma lista de pares [schema, tabela]."
        )
    return raw[0], raw[1]


def _account_pair(engine: str, param: Param, raw: Any) -> tuple[str, str]:
    """Uma conta do lote: [usuário, host]; no PostgreSQL o host é vazio."""
    if (
        not isinstance(raw, list | tuple)
        or len(raw) != TABLE_PAIR
        or any(not isinstance(part, str) or "\x00" in part for part in raw)
        or not raw[0]
        or bool(raw[1]) != (engine == "mysql")
    ):
        raise InterventionError(
            "invalid_params", f"{param.name} precisa ser uma lista de pares [usuário, host]."
        )
    return raw[0], raw[1]


def _before_statements(item: Intervention, params: Mapping[str, Any]) -> list[str]:
    """Os comandos que abrem um lote de tabelas: um por schema, se o parâmetro estiver ligado."""
    if item.repeat_before is None:
        return []
    name, template = item.repeat_before
    raw = params.get(name)
    if raw is None or raw is False:
        return []
    if raw is not True:
        raise InterventionError("invalid_params", f"{name} precisa ser verdadeiro ou falso.")
    schemas = list(dict.fromkeys(pair[0] for pair in repeat_values(item, params)))
    kinds = {p.name: p for p in item.params} | {"schema": Param("schema", "ident")}
    return [
        _PLACEHOLDER.sub(
            lambda m, schema=schema: _value(  # type: ignore[misc]
                item.engine, kinds[m[1]], schema if m[1] == "schema" else params.get(m[1])
            ),
            template,
        )
        for schema in schemas
    ]


def _value(
    engine: str,
    param: Param,
    raw: Any,
    reveal: Callable[[str], str] | None = None,
) -> str:
    if param.kind == "secret":
        secret = _check_secret(param, raw)
        # sem `reveal` o valor nunca sai daqui: só a execução passa a função que o revela
        return MASK if reveal is None else _quote_secret(engine, reveal(secret))
    if param.kind == "privs":
        return _privileges(param, raw)
    if param.kind == "flag":
        return _flag(param, raw)
    # `ints`: aqui chega um valor do lote por vez
    if param.kind in {"int", "ints"}:
        if isinstance(raw, bool) or not isinstance(raw, int | str):
            raise InterventionError("invalid_params", f"{param.name} precisa ser inteiro.")
        text = str(raw).strip()
        if not re.fullmatch(r"-?\d+", text):
            raise InterventionError("invalid_params", f"{param.name} precisa ser inteiro.")
        number = int(text)
        low, high = param.minimum, param.maximum
        if (low is not None and number < low) or (high is not None and number > high):
            if low is not None and high is not None:
                faixa = f"estar entre {low} e {high}"
            else:
                faixa = f"ser no mínimo {low}" if low is not None else f"ser no máximo {high}"
            raise InterventionError(
                "invalid_params",
                f"{param.name} precisa {faixa}.",
                {"param": param.name, "minimum": low, "maximum": high},
            )
        return str(number)
    return _name(engine, param, raw)


def _name(engine: str, param: Param, raw: Any) -> str:
    """Um nome ou texto já entre aspas do banco: tabela ou conta de um lote, `ident` ou `text`."""
    if param.kind == "tables":
        # `tables`: aqui chega uma tabela do lote por vez
        return ".".join(_quote_ident(engine, part) for part in _table_pair(param, raw))
    if param.kind == "accounts":
        user, host = _account_pair(engine, param, raw)
        if engine == "postgresql":
            return _quote_ident(engine, user)
        return f"{_quote_text(engine, user)}@{_quote_text(engine, host)}"
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        raise InterventionError("invalid_params", f"{param.name} precisa ser um texto.")
    return _quote_ident(engine, raw) if param.kind == "ident" else _quote_text(engine, raw)


STATEMENT_SEPARATOR = ";\n"


def render_statements(
    item: Intervention,
    params: Mapping[str, Any],
    reveal: Callable[[str], str] | None = None,
) -> list[str]:
    """Os comandos, um por vez, na ordem em que rodam.

    Uma intervenção pode ter mais de um comando, separados por `;` + quebra de linha no `sql`
    (ex.: ALTER SYSTEM e depois pg_reload_conf, que não podem ir juntos numa transação). A
    separação é feita no modelo, antes dos valores entrarem.

    Parâmetros `secret` saem como `'***'`, a menos que `reveal` seja dado (só a execução faz isso):
    ele recebe o valor e devolve o que vai para o banco (o próprio texto ou o hash SCRAM).
    """
    if item.repeat_param is not None:
        _check_names(item, params)
        name = item.repeat_param
        return [
            *_before_statements(item, params),
            *(
                _render_one(item, part, {**params, name: value}, reveal)
                for value in repeat_values(item, params)
                for part in _parts(item)
            ),
        ]
    rendered = render_sql(item, params, reveal)
    if STATEMENT_SEPARATOR not in item.sql:
        return [rendered]
    return [_render_one(item, part, params, reveal) for part in _parts(item)]


def _parts(item: Intervention) -> list[str]:
    return [part for part in item.sql.split(STATEMENT_SEPARATOR) if part.strip()]


def rest_of_value(item: Intervention, number: int) -> int:
    """Num lote com mais de um comando por valor, quantos do mesmo valor ainda viriam
    depois do comando `number` (a partir de 1): se ele falhou, esses não rodam."""
    if item.repeat_param is None or item.repeat_before is not None:
        return 0
    return -number % len(_parts(item))


def _render_one(
    item: Intervention,
    template: str,
    params: Mapping[str, Any],
    reveal: Callable[[str], str] | None = None,
) -> str:
    kinds = {p.name: p for p in item.params}

    def replace(match: re.Match[str]) -> str:
        return _value(item.engine, kinds[match[1]], params.get(match[1]), reveal)

    return _PLACEHOLDER.sub(replace, template)


def _check_names(item: Intervention, params: Mapping[str, Any]) -> None:
    # `flag` e `switch` são opcionais: ausentes valem desligado
    optional = {"flag", "switch"}
    missing = [p.name for p in item.params if p.name not in params and p.kind not in optional]
    extra = sorted(set(params) - {p.name for p in item.params})
    if missing or extra:
        raise InterventionError(
            "invalid_params",
            "Parâmetros da intervenção não batem com a declaração.",
            {"missing": missing, "unexpected": extra},
        )


def repeat_values(item: Intervention, params: Mapping[str, Any]) -> list[Any]:
    """Os valores do lote, validados, sem repetidos e na ordem dada.

    Inteiros ou pares: (schema, tabela) em `tables`, (usuário, host) em `accounts`. Recusa lista
    vazia, valor inválido e mais valores que `MAX_REPEAT_VALUES` (ou `MAX_REPEAT_TABLES`).
    """
    if item.repeat_param is None:
        return []
    name = item.repeat_param
    raw = params.get(name)
    if not isinstance(raw, list | tuple) or not raw:
        raise InterventionError(
            "invalid_params", f"{name} precisa ser uma lista com ao menos um valor."
        )
    param = next(p for p in item.params if p.name == name)

    def read(entry: Any) -> Any:
        if param.kind == "tables":
            return _table_pair(param, entry)
        if param.kind == "accounts":
            return _account_pair(item.engine, param, entry)
        return int(_value(item.engine, param, entry))

    # `dict` guarda a ordem e descarta repetidos sem percorrer a lista a cada valor
    values = list(dict.fromkeys(read(entry) for entry in raw))
    maximum = MAX_REPEAT_TABLES if param.kind == "tables" else MAX_REPEAT_VALUES
    if len(values) > maximum:
        raise InterventionError(
            "invalid_params",
            f"{name} aceita no máximo {maximum} valores de uma vez.",
            {"param": name, "maximum_count": maximum},
        )
    return values


def render_sql(
    item: Intervention,
    params: Mapping[str, Any],
    reveal: Callable[[str], str] | None = None,
) -> str:
    """O comando exato que vai rodar, com cada parâmetro validado e entre aspas do banco.

    Sem `reveal`, os parâmetros `secret` aparecem como `'***'` (prévia e histórico).
    """
    if item.repeat_param is not None:
        # Lote: um comando por valor, na ordem em que rodam
        return STATEMENT_SEPARATOR.join(render_statements(item, params, reveal))
    _check_names(item, params)
    kinds = {p.name: p for p in item.params}

    def replace(match: re.Match[str]) -> str:
        return _value(item.engine, kinds[match[1]], params.get(match[1]), reveal)

    return _PLACEHOLDER.sub(replace, item.sql)


def secret_values(item: Intervention, params: Mapping[str, Any]) -> list[str]:
    """Os valores dos parâmetros `secret` (para mascarar mensagens de erro)."""
    return [
        str(params[p.name])
        for p in item.params
        if p.kind == "secret" and isinstance(params.get(p.name), str) and params[p.name]
    ]


def mask_secrets(text: str, secrets: Iterable[str]) -> str:
    """Troca por `***` cada valor secreto que o texto repita, também com aspas ou barras
    dobradas como o banco as escreve numa mensagem de erro."""
    variants: set[str] = set()
    for secret in secrets:
        if not secret:
            continue
        for first in (secret, secret.replace("\\", "\\\\")):
            variants.add(first)
            variants.add(first.replace("'", "''"))
    for variant in sorted(variants, key=len, reverse=True):
        text = text.replace(variant, MASK_PLAIN)
    return text
