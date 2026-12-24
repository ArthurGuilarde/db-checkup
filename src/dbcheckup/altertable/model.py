"""Tipos do motor de alteração de tabela: o que se leu, o que se quer mudar e o que volta à tela.

As formas que vão à interface são as do contrato com a tela; as mensagens são um
código estável com parâmetros (`Msg`), e a tela traduz (`erTable.msg.<code>`).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict

from dbcheckup.editor.edit import Engine

DEFAULT_LOCK_WAIT_S = 5
MAX_LOCK_WAIT_S = 3600
MAX_COLUMN_CHANGES = 200
MAX_NEW_INDEXES = 20
MAX_INDEX_COLUMNS = 32


class Msg(TypedDict):
    code: str
    params: dict[str, str | int]


def msg(code: str, **params: str | int) -> Msg:
    return {"code": code, "params": params}


class DesignError(Exception):
    """Erro estável do motor: tabela que não existe ou mudanças malformadas."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# --- o que se leu do banco ------------------------------------------------------------------------


@dataclass
class ColumnInfo:
    name: str
    type: str
    nullable: bool
    #: expressão SQL pronta ('new', 0, now()) ou None quando não há padrão
    default: str | None = None
    comment: str | None = None
    is_primary: bool = False
    is_foreign: bool = False
    referenced: bool = False
    generated: bool = False
    auto_increment: bool = False
    #: nome da chave estrangeira que usa a coluna (de um lado ou do outro)
    fk_constraint: str | None = None
    #: PostgreSQL: a tabela do outro lado de cada chave estrangeira da coluna (`schema.tabela`)
    fk_tables: list[str] = field(default_factory=list)
    #: PostgreSQL: views (e materialized views) que dependem da coluna
    views: list[str] = field(default_factory=list)
    #: PostgreSQL: coluna IDENTITY
    identity: bool = False
    #: PostgreSQL: COLLATE a repetir (só quando não é o do tipo); já citado
    collation: str | None = None
    #: PostgreSQL: oid do tipo atual
    type_oid: int = 0
    #: PostgreSQL: coluna usada por uma restrição CHECK
    in_check: bool = False
    #: MySQL: a definição da coluna como o SHOW CREATE TABLE mostra
    definition: Any = None
    #: MySQL: bytes por caractere do charset da coluna
    char_bytes: int = 4


@dataclass
class IndexInfo:
    name: str
    columns: list[str]
    is_unique: bool
    is_primary: bool
    #: índice que pode ser comparado com um novo (sem expressão, predicado ou prefixo)
    plain: bool = True


@dataclass
class TargetType:
    """PostgreSQL: o que o catálogo diz do tipo novo de uma coluna."""

    valid: bool
    category: str = ""
    #: há conversão automática (de atribuição) do tipo atual para o novo
    assignment: bool = False


@dataclass
class TableInfo:
    engine: Engine
    version: str
    major: int
    schema: str
    table: str
    rows_estimate: int | None
    bytes: int | None
    columns: list[ColumnInfo]
    indexes: list[IndexInfo]
    blocked: Msg | None = None
    #: MySQL: sql_mode da sessão tem STRICT
    strict: bool = True
    fulltext: bool = False
    spatial: bool = False
    #: PostgreSQL: nomes pedidos para índice novo que já existem no schema
    taken_names: set[str] = field(default_factory=set)
    #: PostgreSQL: tipos novos, por coluna
    targets: dict[str, TargetType] = field(default_factory=dict)

    def column(self, name: str) -> ColumnInfo | None:
        return next((c for c in self.columns if c.name == name), None)


# --- o que a tela manda ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ColumnChange:
    name: str
    type: str | None = None
    nullable: bool | None = None
    has_default: bool = False
    default: str | None = None


@dataclass(frozen=True)
class NewIndex:
    name: str
    #: (coluna, decrescente)
    columns: tuple[tuple[str, bool], ...]
    unique: bool = False
    concurrently: bool = False


@dataclass(frozen=True)
class Changes:
    columns: tuple[ColumnChange, ...]
    indexes: tuple[NewIndex, ...]
    lock_wait_s: int = DEFAULT_LOCK_WAIT_S


def _fail(message: str) -> DesignError:
    return DesignError("invalid_params", message)


def _column_change(item: object) -> ColumnChange:
    if not isinstance(item, Mapping) or not isinstance(item.get("name"), str):
        raise _fail("Cada coluna mudada precisa de um nome.")
    kind, nullable, default = item.get("type"), item.get("nullable"), item.get("default")
    if kind is not None and not isinstance(kind, str):
        raise _fail("type precisa ser um texto.")
    if nullable is not None and not isinstance(nullable, bool):
        raise _fail("nullable precisa ser verdadeiro ou falso.")
    if default is not None and not isinstance(default, str):
        raise _fail("default precisa ser um texto ou null.")
    return ColumnChange(str(item["name"]), kind, nullable, "default" in item, default)


def _new_index(item: object) -> NewIndex:
    if not isinstance(item, Mapping) or not isinstance(item.get("name"), str):
        raise _fail("Cada índice precisa de um nome.")
    raw = item.get("columns")
    if not isinstance(raw, list) or len(raw) > MAX_INDEX_COLUMNS:
        raise _fail("columns do índice precisa ser uma lista.")
    columns: list[tuple[str, bool]] = []
    for column in raw:
        if not isinstance(column, Mapping) or not isinstance(column.get("name"), str):
            raise _fail("Cada coluna do índice precisa de um nome.")
        columns.append((str(column["name"]), column.get("desc") is True))
    if len({name for name, _ in columns}) != len(columns):
        raise _fail("O índice repete uma coluna.")
    return NewIndex(
        str(item["name"]),
        tuple(columns),
        item.get("unique") is True,
        item.get("concurrently") is True,
    )


def parse_changes(data: object) -> Changes:
    """As mudanças estruturadas da tela; a tela nunca manda SQL."""
    if not isinstance(data, Mapping):
        raise _fail("changes precisa ser um objeto.")
    columns, indexes = data.get("columns") or [], data.get("indexes") or []
    wait = data.get("lock_wait_s", DEFAULT_LOCK_WAIT_S)
    if not isinstance(columns, list) or not isinstance(indexes, list):
        raise _fail("columns e indexes precisam ser listas.")
    if len(columns) > MAX_COLUMN_CHANGES or len(indexes) > MAX_NEW_INDEXES:
        raise _fail("Mudanças demais de uma vez.")
    if isinstance(wait, bool) or not isinstance(wait, int) or not 1 <= wait <= MAX_LOCK_WAIT_S:
        raise _fail(f"lock_wait_s precisa ser um inteiro de 1 a {MAX_LOCK_WAIT_S}.")
    changed = tuple(_column_change(c) for c in columns)
    if len({c.name for c in changed}) != len(changed):
        raise _fail("Coluna repetida nas mudanças.")
    return Changes(changed, tuple(_new_index(i) for i in indexes), wait)


# --- o que volta à tela ---------------------------------------------------------------------------

StatementKind = Literal["session", "alter", "index"]
Lock = Literal["none", "writes", "all"]
Rewrite = Literal["none", "copy", "rebuild", "scan"]


class Statement(TypedDict):
    sql: str
    kind: StatementKind
    lock: Lock
    rewrite: Rewrite
    subject: str
    notes: list[Msg]


class DesignPlan(TypedDict):
    statements: list[Statement]
    problems: list[Msg]
    warnings: list[Msg]
    lossy: bool
    needs_name: bool


class CheckItem(TypedDict):
    level: Literal["ok", "warn", "error"]
    msg: Msg


class BlockingSession(TypedDict):
    pid: int
    user: str
    seconds: int


class DesignCheck(TypedDict):
    items: list[CheckItem]
    sessions: list[BlockingSession]
