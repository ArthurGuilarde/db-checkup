"""Edição rápida na grade do editor SQL: tabela única, chave e os comandos exatos.

Só dá para editar o resultado de um `SELECT` simples de **uma tabela** (sem JOIN, GROUP BY,
DISTINCT, UNION…) cuja chave primária (ou índice único sem nulos) está nas colunas devolvidas.
As mudanças chegam estruturadas (chave original + valores novos) e viram `UPDATE`, `INSERT` e
`DELETE` com valores citados pelas regras do banco e `WHERE` pela chave: o que a prévia mostra é
exatamente o que roda.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, TypedDict

from dbcheckup.dbaccess import Session

Engine = Literal["postgresql", "mysql"]

MAX_CHANGES = 500
QUALIFIED = 2

_IDENT = r'(?:"(?:[^"]|"")+"|`(?:[^`]|``)+`|[A-Za-z_][\w$]*)'
_SELECT = re.compile(
    rf"^\s*select\s+(?P<list>.+?)\s+from\s+(?P<name>{_IDENT}(?:\s*\.\s*{_IDENT})?)"
    rf"(?P<rest>(?:\s+.*)?)$",
    re.IGNORECASE | re.DOTALL,
)
_REST = re.compile(
    r"^(?:\s+(?:as\s+)?(?!(?:where|order|limit|offset|fetch|for|join|inner|left|right|full|cross|"
    r"natural|group|having|union|intersect|except|window|lateral|using|on|tablesample)\b)"
    rf"{_IDENT})?(?P<tail>\s+(?:where|order\s+by|limit|offset|fetch)\b.*)?\s*$",
    re.IGNORECASE | re.DOTALL,
)
_COMPLEX = re.compile(
    r"\b(join|union|intersect|except|group\s+by|having|window|for\s+(update|share)|into|"
    r"distinct)\b",
    re.IGNORECASE,
)
_BINARY_TYPES = {
    "bytea",
    "blob",
    "tinyblob",
    "mediumblob",
    "longblob",
    "binary",
    "varbinary",
    "geometry",
    "array",
}

Value = str | int | float | bool | None


class EditError(Exception):
    """Motivo estável de a grade não poder ser editada, ou de as mudanças serem inválidas."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


@dataclass(frozen=True)
class TableRef:
    schema: str | None
    name: str


class Column(TypedDict):
    name: str
    type: str
    # binário, array ou geometria: o texto da grade não volta ao banco sem perder dados
    readonly: bool
    nullable: bool


class TableMeta(TypedDict):
    schema: str
    table: str
    columns: list[Column]
    # cada chave possível: PRIMARY KEY primeiro, depois índices únicos sem nulos
    keys: list[list[str]]


class EditInfo(TypedDict):
    editable: bool
    # quando não dá: no_single_table, no_key, key_not_in_result, columns_not_plain, safe_mode…
    reason: str
    schema: str
    table: str
    key: list[str]
    columns: list[Column]


class RowChange(TypedDict, total=False):
    key: dict[str, Value]
    set: dict[str, Value]
    values: dict[str, Value]


class Changes(TypedDict):
    updates: list[RowChange]
    inserts: list[RowChange]
    deletes: list[RowChange]


def _unquote(text: str) -> tuple[str, bool]:
    text = text.strip()
    if text.startswith('"'):
        return text[1:-1].replace('""', '"'), True
    if text.startswith("`"):
        return text[1:-1].replace("``", "`"), True
    return text, False


def parse_single_table(sql: str, engine: Engine) -> TableRef:
    """A tabela de um `SELECT` simples; `EditError("no_single_table")` se não for um."""
    text = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    text = (
        re.sub(r"(--|#)[^\n]*", " ", text) if engine == "mysql" else re.sub(r"--[^\n]*", " ", text)
    )
    text = text.strip().rstrip(";").strip()
    match = _SELECT.match(text)
    if match is None or ";" in text:
        raise EditError("no_single_table")
    rest = match["rest"] or ""
    if rest.lstrip().startswith(",") or _COMPLEX.search(match["list"]):
        raise EditError("no_single_table")
    tail = _REST.match(rest)
    if tail is None:
        raise EditError("no_single_table")
    clause = tail["tail"] or ""
    # a tabela pode ter alias; o resto só pode ser WHERE/ORDER BY/LIMIT… sem construções complexas
    if _COMPLEX.search(clause) or re.search(r"\bselect\b", clause, re.IGNORECASE):
        raise EditError("no_single_table")
    if re.search(r"\bselect\b", match["list"], re.IGNORECASE):
        raise EditError("no_single_table")
    parts = re.findall(_IDENT, match["name"])
    if len(parts) == QUALIFIED:
        schema, _ = _unquote(parts[0])
        name, _ = _unquote(parts[1])
        return TableRef(schema, name)
    name, quoted = _unquote(parts[0])
    return TableRef(None, name if quoted or engine == "mysql" else name.lower())


def quote_ident(engine: Engine, name: str) -> str:
    if engine == "mysql":
        return "`" + name.replace("`", "``") + "`"
    return '"' + name.replace('"', '""') + '"'


def quote_value(engine: Engine, value: Value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise EditError("invalid_value", "Número inválido.")
        return repr(value)
    if "\x00" in value:
        raise EditError("invalid_value", "O texto tem um caractere nulo.")
    escaped = value.replace("'", "''")
    if engine == "mysql":
        escaped = escaped.replace("\\", "\\\\")
    return "'" + escaped + "'"


def _full_name(engine: Engine, schema: str, table: str) -> str:
    return f"{quote_ident(engine, schema)}.{quote_ident(engine, table)}"


def read_table_meta(session: Session, engine: Engine, ref: TableRef) -> TableMeta:
    """Colunas e chaves da tabela, lidas do catálogo do banco."""
    if engine == "postgresql":
        qualified = (
            f"{quote_ident(engine, ref.schema)}.{quote_ident(engine, ref.name)}"
            if ref.schema
            else quote_ident(engine, ref.name)
        )
        found = session.fetch_all(
            "SELECT n.nspname, c.relname, c.relkind FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE c.oid = to_regclass(%s)",
            (qualified,),
        )
        if not found or found[0][2] not in ("r", "p"):
            raise EditError("table_not_found")
        schema, table = str(found[0][0]), str(found[0][1])
        rows = session.fetch_all(
            "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
            "WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position",
            (schema, table),
        )
        key_rows = session.fetch_all(
            "SELECT i.indisprimary, array_agg(a.attname::text ORDER BY k.ord), "
            "bool_and(a.attnotnull) FROM pg_index i "
            "JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, ord) ON true "
            "JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum "
            "WHERE i.indrelid = to_regclass(%s) AND i.indisunique AND i.indisvalid "
            "AND i.indpred IS NULL AND i.indexprs IS NULL "
            "GROUP BY i.indexrelid, i.indisprimary ORDER BY i.indisprimary DESC, i.indexrelid",
            (_full_name(engine, schema, table),),
        )
        keys = [list(map(str, r[1])) for r in key_rows if r[0] or r[2]]
    else:
        schema_name = ref.schema
        if schema_name is None:
            current = session.fetch_all("SELECT DATABASE()")
            if not current or current[0][0] is None:
                raise EditError("table_not_found")
            schema_name = str(current[0][0])
        schema, table = schema_name, ref.name
        rows = session.fetch_all(
            "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
            "WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position",
            (schema, table),
        )
        stats = session.fetch_all(
            "SELECT index_name, non_unique, column_name, nullable FROM "
            "information_schema.statistics WHERE table_schema = %s AND table_name = %s "
            "ORDER BY (index_name = 'PRIMARY') DESC, index_name, seq_in_index",
            (schema, table),
        )
        grouped: dict[str, list[tuple[Any, ...]]] = {}
        for row in stats:
            grouped.setdefault(str(row[0]), []).append(row)
        keys = []
        for name, items in grouped.items():
            if any(r[1] != 0 for r in items) or any(r[2] is None for r in items):
                continue
            if name != "PRIMARY" and any(str(r[3]).upper() == "YES" for r in items):
                continue
            keys.append([str(r[2]) for r in items])
    if not rows:
        raise EditError("table_not_found")
    columns: list[Column] = [
        {
            "name": str(r[0]),
            "type": str(r[1]),
            "readonly": str(r[1]).lower() in _BINARY_TYPES,
            "nullable": str(r[2]).upper() == "YES",
        }
        for r in rows
    ]
    return {"schema": schema, "table": table, "columns": columns, "keys": keys}


def edit_info(meta: TableMeta, result_columns: Sequence[str]) -> EditInfo:
    """Dá para editar este resultado? Qual chave usa?"""
    base: EditInfo = {
        "editable": False,
        "reason": "",
        "schema": meta["schema"],
        "table": meta["table"],
        "key": [],
        "columns": meta["columns"],
    }
    names = {c["name"] for c in meta["columns"]}
    if len(set(result_columns)) != len(result_columns) or not set(result_columns) <= names:
        return {**base, "reason": "columns_not_plain"}
    if not meta["keys"]:
        return {**base, "reason": "no_key"}
    for key in meta["keys"]:
        if set(key) <= set(result_columns):
            return {**base, "editable": True, "key": key}
    return {**base, "reason": "key_not_in_result"}


def _check_values(meta: TableMeta, values: Mapping[str, Value], *, writable: bool) -> None:
    by_name = {c["name"]: c for c in meta["columns"]}
    for name in values:
        column = by_name.get(name)
        if column is None:
            raise EditError("invalid_column", f"Coluna desconhecida: {name}")
        if writable and column["readonly"]:
            raise EditError("readonly_column", f"A coluna {name} não é editável aqui.")


def _where(engine: Engine, key_columns: list[str], key: Mapping[str, Value]) -> str:
    if set(key) != set(key_columns):
        raise EditError("invalid_key", "A chave da linha não bate com a chave da tabela.")
    parts = []
    for name in key_columns:
        value = key[name]
        if value is None:
            raise EditError("invalid_key", "A chave da linha não pode ser NULL.")
        parts.append(f"{quote_ident(engine, name)} = {quote_value(engine, value)}")
    return " AND ".join(parts)


def build_statements(
    engine: Engine, meta: TableMeta, key_columns: list[str], changes: Changes
) -> list[str]:
    """Os comandos exatos, em ordem: apagar, atualizar, inserir. O banco valida a chave."""
    if key_columns not in meta["keys"]:
        raise EditError("invalid_key", "Essa não é uma chave única da tabela.")
    updates, inserts, deletes = changes["updates"], changes["inserts"], changes["deletes"]
    if not (updates or inserts or deletes):
        raise EditError("no_changes", "Não há mudanças para salvar.")
    if len(updates) + len(inserts) + len(deletes) > MAX_CHANGES:
        raise EditError("too_many_changes", f"No máximo {MAX_CHANGES} mudanças por vez.")
    table = _full_name(engine, meta["schema"], meta["table"])
    statements: list[str] = []
    for item in deletes:
        statements.append(
            f"DELETE FROM {table} WHERE {_where(engine, key_columns, item.get('key', {}))}"
        )
    for item in updates:
        assigned = item.get("set", {})
        if not assigned:
            raise EditError("no_changes", "Atualização sem colunas.")
        _check_values(meta, assigned, writable=True)
        sets = ", ".join(
            f"{quote_ident(engine, n)} = {quote_value(engine, v)}" for n, v in assigned.items()
        )
        where = _where(engine, key_columns, item.get("key", {}))
        statements.append(f"UPDATE {table} SET {sets} WHERE {where}")
    for item in inserts:
        values = item.get("values", {})
        _check_values(meta, values, writable=True)
        if not values:
            statements.append(
                f"INSERT INTO {table} DEFAULT VALUES"
                if engine == "postgresql"
                else f"INSERT INTO {table} () VALUES ()"
            )
            continue
        names = ", ".join(quote_ident(engine, n) for n in values)
        literals = ", ".join(quote_value(engine, v) for v in values.values())
        statements.append(f"INSERT INTO {table} ({names}) VALUES ({literals})")
    return statements


def expects_one_row(statement: str) -> bool:
    """UPDATE e DELETE por chave afetam exatamente uma linha; o INSERT não é conferido."""
    return statement.startswith(("UPDATE ", "DELETE "))
