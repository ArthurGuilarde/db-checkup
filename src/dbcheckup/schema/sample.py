"""Amostra de linhas de uma tabela para a Inspeção do Diagrama ER. Só leitura e leve.

Sem `ORDER BY` nem contagem: o banco devolve as primeiras 20 linhas que achar. Textos vêm cortados
do servidor e dos binários só vem o tamanho. Nada é guardado nem escrito em log.
"""

from __future__ import annotations

import datetime as dt
from typing import Any, TypedDict

from dbcheckup.dbaccess import DbAccessError, ErrorKind, Session
from dbcheckup.editor.edit import Engine, quote_ident

SAMPLE_LIMIT = 20
SAMPLE_TIMEOUT_MS = 5_000
MAX_CELL_CHARS = 200

_MY_BINARY = frozenset(
    [
        "binary",
        "varbinary",
        "tinyblob",
        "blob",
        "mediumblob",
        "longblob",
        "geometry",
        "point",
        "linestring",
        "polygon",
        "multipoint",
        "multilinestring",
        "multipolygon",
        "geometrycollection",
        "geomcollection",
    ]
)


class Cell(TypedDict):
    #: o texto (cortado) ou, nos binários, o tamanho em bytes
    text: str
    cut: bool
    binary: bool


class SampleColumn(TypedDict):
    name: str
    type: str


class TableSample(TypedDict):
    columns: list[SampleColumn]
    rows: list[list[Cell | None]]
    limit: int
    read_at: str


class SampleError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _text(value: Any) -> str:
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)


def _columns(
    session: Session, engine: Engine, schema: str, table: str
) -> list[tuple[str, str, str]]:
    """(nome, tipo mostrado, tipo base)."""
    if engine == "mysql":
        rows = session.fetch_all(
            "SELECT column_name, column_type, data_type FROM information_schema.columns "
            "WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position",
            (schema, table),
        )
    else:
        rows = session.fetch_all(
            "SELECT a.attname, format_type(a.atttypid, a.atttypmod), "
            "format_type(a.atttypid, NULL) "
            "FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_class c ON c.oid = a.attrelid "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = %s AND c.relname = %s AND c.relkind IN ('r', 'p') "
            "AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum",
            (schema, table),
        )
    return [(_text(r[0]), _text(r[1]), _text(r[2]).lower()) for r in rows]


def _expression(engine: Engine, name: str, base: str) -> tuple[str, bool]:
    column = quote_ident(engine, name)
    take = MAX_CELL_CHARS + 1
    if engine == "postgresql":
        if base == "bytea":
            return f"octet_length({column})", True
        return f"left({column}::text, {take})", False
    if base in _MY_BINARY:
        return f"LENGTH({column})", True
    value = f"{column}+0" if base == "bit" else column
    return f"LEFT(CAST({value} AS CHAR), {take})", False


def _cell(value: Any, binary: bool) -> Cell | None:
    if value is None:
        return None
    text = _text(value)
    cut = not binary and len(text) > MAX_CELL_CHARS
    return {"text": text[:MAX_CELL_CHARS] if cut else text, "cut": cut, "binary": binary}


def _refuse_without_permission(session: Session, full_name: str) -> None:
    """O MySQL esconde as colunas de quem não pode ler: o próprio SELECT diz o motivo."""
    try:
        session.fetch_all(f"SELECT 1 FROM {full_name} LIMIT 0")
    except DbAccessError as exc:
        if exc.kind == ErrorKind.PERMISSION_DENIED:
            raise


def read_sample(session: Session, engine: Engine, schema: str, table: str) -> TableSample:
    if not session.read_only:
        raise SampleError("not_read_only", "A amostra só roda em sessão somente leitura.")
    columns = _columns(session, engine, schema, table)
    full_name = f"{quote_ident(engine, schema)}.{quote_ident(engine, table)}"
    if not columns:
        if engine == "mysql":
            _refuse_without_permission(session, full_name)
        raise SampleError("table_not_found", f"Tabela não encontrada: {schema}.{table}")
    picked = [_expression(engine, name, base) for name, _, base in columns]
    select = ", ".join(expression for expression, _ in picked)
    rows = session.fetch_all(f"SELECT {select} FROM {full_name} LIMIT {SAMPLE_LIMIT}")
    return {
        "columns": [{"name": name, "type": kind} for name, kind, _ in columns],
        "rows": [
            [_cell(value, binary) for value, (_, binary) in zip(row, picked, strict=True)]
            for row in rows
        ],
        "limit": SAMPLE_LIMIT,
        "read_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
    }
