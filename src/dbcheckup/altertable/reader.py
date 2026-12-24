"""Leitura da tabela que vai ser alterada, direto do catálogo de cada banco. Só leitura."""

from __future__ import annotations

import re
from typing import Any, TypedDict

from dbcheckup.altertable.model import (
    Changes,
    ColumnInfo,
    DesignError,
    IndexInfo,
    Msg,
    TableInfo,
    TargetType,
    msg,
)
from dbcheckup.altertable.mysql_column import ColumnDefinition, column_definitions
from dbcheckup.altertable.types import (
    MYSQL_SUGGESTIONS,
    PG_SUGGESTIONS,
    SqlType,
    UnsafeTextError,
    family_of,
    parse_type,
    type_sql,
)
from dbcheckup.dbaccess import DbAccessError, ErrorKind, Session
from dbcheckup.editor.edit import Engine, quote_ident


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return "" if value is None else str(value)


def _not_found(schema: str, table: str) -> DesignError:
    return DesignError("table_not_found", f"Tabela não encontrada: {schema}.{table}")


# --- PostgreSQL -----------------------------------------------------------------------------------

_PG_TABLE = """
SELECT c.oid, c.relkind, c.relispartition, c.reltuples, pg_total_relation_size(c.oid),
       EXISTS (SELECT 1 FROM pg_catalog.pg_inherits i
               WHERE i.inhrelid = c.oid OR i.inhparent = c.oid)
FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = %s AND c.relname = %s AND c.relkind IN ('r', 'p')
"""

_PG_COLUMNS = """
SELECT a.attnum, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull,
       pg_get_expr(d.adbin, d.adrelid), a.attidentity, a.attgenerated,
       col_description(a.attrelid, a.attnum), a.atttypid,
       CASE WHEN a.attcollation <> t.typcollation THEN
         (SELECT quote_ident(cn.nspname) || '.' || quote_ident(co.collname)
            FROM pg_catalog.pg_collation co
            JOIN pg_catalog.pg_namespace cn ON cn.oid = co.collnamespace
           WHERE co.oid = a.attcollation) END
FROM pg_catalog.pg_attribute a
JOIN pg_catalog.pg_type t ON t.oid = a.atttypid
LEFT JOIN pg_catalog.pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
WHERE a.attrelid = %s AND a.attnum > 0 AND NOT a.attisdropped
ORDER BY a.attnum
"""

_PG_CONSTRAINTS = """
SELECT k.conname, k.contype, k.conrelid, k.confrelid, k.conkey, k.confkey,
       n.nspname || '.' || o.relname
FROM pg_catalog.pg_constraint k
LEFT JOIN pg_catalog.pg_class o
  ON k.contype = 'f' AND o.oid = CASE WHEN k.conrelid = %s THEN k.confrelid ELSE k.conrelid END
LEFT JOIN pg_catalog.pg_namespace n ON n.oid = o.relnamespace
WHERE k.conrelid = %s OR k.confrelid = %s
ORDER BY k.conname
"""

_PG_VIEWS = """
SELECT DISTINCT d.refobjsubid, n.nspname || '.' || v.relname
FROM pg_catalog.pg_depend d
JOIN pg_catalog.pg_rewrite r ON r.oid = d.objid
JOIN pg_catalog.pg_class v ON v.oid = r.ev_class
JOIN pg_catalog.pg_namespace n ON n.oid = v.relnamespace
WHERE d.classid = 'pg_catalog.pg_rewrite'::regclass
  AND d.refclassid = 'pg_catalog.pg_class'::regclass
  AND d.refobjid = %s AND v.oid <> d.refobjid
ORDER BY 1, 2
"""

_PG_INDEXES = """
SELECT ic.relname, i.indisunique, i.indisprimary, a.attname,
       pg_get_indexdef(i.indexrelid, k.ord, true),
       i.indpred IS NULL AND i.indisvalid AND am.amname = 'btree'
FROM pg_catalog.pg_index i
JOIN pg_catalog.pg_class ic ON ic.oid = i.indexrelid
JOIN pg_catalog.pg_am am ON am.oid = ic.relam
CROSS JOIN LATERAL generate_series(1, i.indnkeyatts) AS k(ord)
LEFT JOIN pg_catalog.pg_attribute a
  ON a.attrelid = i.indrelid AND a.attnum = i.indkey[k.ord - 1]
WHERE i.indrelid = %s
ORDER BY ic.relname, k.ord
"""


def _pg_indexes(session: Session, oid: int) -> list[IndexInfo]:
    found: dict[str, IndexInfo] = {}
    for name, unique, primary, column, definition, plain in session.fetch_all(_PG_INDEXES, (oid,)):
        index = found.setdefault(
            _text(name), IndexInfo(_text(name), [], bool(unique), bool(primary), bool(plain))
        )
        index.columns.append(_text(definition) if column is None else _text(column))
        index.plain = index.plain and column is not None
    return list(found.values())


def _read_postgres(  # noqa: PLR0912 - um passo por parte do catálogo
    session: Session, schema: str, table: str, changes: Changes | None
) -> TableInfo:
    found = session.fetch_all(_PG_TABLE, (schema, table))
    if not found:
        raise _not_found(schema, table)
    oid, kind, partition, rows, size, inherits = found[0]
    columns: dict[int, ColumnInfo] = {}
    for r in session.fetch_all(_PG_COLUMNS, (oid,)):
        identity, generated = _text(r[5]), _text(r[6])
        default = None if r[4] is None or generated else _text(r[4])
        columns[int(r[0])] = ColumnInfo(
            name=_text(r[1]),
            type=_text(r[2]),
            nullable=not r[3],
            default=None if identity else default,
            comment=None if r[7] is None else _text(r[7]),
            generated=bool(generated),
            identity=bool(identity),
            auto_increment=bool(identity) or (default or "").startswith("nextval("),
            type_oid=int(r[8]),
            collation=None if r[9] is None else _text(r[9]),
        )
    for name, kind_code, child, parent, keys, parent_keys, other in session.fetch_all(
        _PG_CONSTRAINTS, (oid, oid, oid)
    ):
        contype = _text(kind_code)
        if contype == "f" and child != parent:
            for number in (keys if child == oid else parent_keys) or []:
                column = columns.get(number)
                if column is not None and _text(other) not in column.fk_tables:
                    column.fk_tables.append(_text(other))
        if child == oid:
            for number in keys or []:
                column = columns.get(number)
                if column is None:
                    continue
                if contype == "p":
                    column.is_primary = True
                elif contype == "f":
                    column.is_foreign = True
                    column.fk_constraint = _text(name)
                elif contype == "c":
                    column.in_check = True
        if parent == oid and contype == "f":
            for number in parent_keys or []:
                if column := columns.get(number):
                    column.referenced = True
                    column.fk_constraint = column.fk_constraint or _text(name)
    for number, view in session.fetch_all(_PG_VIEWS, (oid,)):
        if column := columns.get(int(number)):
            column.views.append(_text(view))
    version = session.server_version
    blocked = msg("partitioned_table") if _text(kind) == "p" or partition or inherits else None
    info = TableInfo(
        "postgresql",
        version.version,
        version.major,
        schema,
        table,
        None if rows is None or rows < 0 else int(rows),
        None if size is None else int(size),
        list(columns.values()),
        _pg_indexes(session, oid),
        blocked,
    )
    if changes is not None:
        _pg_targets(session, info, changes)
    return info


def _pg_targets(session: Session, info: TableInfo, changes: Changes) -> None:
    """Nomes de índice já usados no schema e o que o catálogo diz de cada tipo novo."""
    names = [i.name for i in changes.indexes]
    if names:
        info.taken_names = {
            _text(r[0])
            for r in session.fetch_all(
                "SELECT c.relname FROM pg_catalog.pg_class c "
                "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = %s AND c.relname = ANY(%s)",
                (info.schema, names),
            )
        }
    for change in changes.columns:
        column = info.column(change.name)
        if column is None or change.type is None:
            continue
        try:
            parse_type("postgresql", change.type)
        except UnsafeTextError:
            continue
        info.targets[change.name] = _pg_target(session, column, type_sql(change.type))


def _pg_target(session: Session, column: ColumnInfo, new_type: str) -> TargetType:
    try:
        found = session.fetch_all(
            "SELECT t.oid, t.typcategory FROM pg_catalog.pg_type t WHERE t.oid = to_regtype(%s)",
            (new_type,),
        )
    except DbAccessError as exc:
        if exc.kind == ErrorKind.CONNECTION_LOST:
            raise
        return TargetType(False)
    if not found:
        return TargetType(False)
    oid, category = found[0]
    cast = oid == column.type_oid or bool(
        session.fetch_all(
            "SELECT 1 FROM pg_catalog.pg_cast WHERE castsource = %s AND casttarget = %s "
            "AND castcontext IN ('a', 'i')",
            (column.type_oid, oid),
        )
    )
    return TargetType(True, _text(category), cast)


# --- MySQL ----------------------------------------------------------------------------------------


def _shown_default(definition: ColumnDefinition, data_type: str) -> str | None:
    """O padrão como expressão pronta: `'new'`, `0`, `CURRENT_TIMESTAMP`, `(uuid())`."""
    value = definition.default
    if value is None or value.upper() == "NULL":
        return None
    numeric = data_type in ("tinyint", "smallint", "mediumint", "int", "bigint", "decimal")
    numeric = numeric or data_type in ("float", "double", "year")
    if numeric and re.fullmatch(r"'-?\d+(\.\d+)?(e[+-]?\d+)?'", value):
        return value[1:-1]
    return value


def _read_mysql(session: Session, schema: str, table: str) -> TableInfo:
    found = session.fetch_all(
        "SELECT table_type, engine, table_rows, data_length + index_length, create_options "
        "FROM information_schema.tables WHERE table_schema = %s AND table_name = %s",
        (schema, table),
    )
    if not found or _text(found[0][0]) != "BASE TABLE":
        raise _not_found(schema, table)
    _, engine, rows, size, options = found[0]
    full_name = f"{quote_ident('mysql', schema)}.{quote_ident('mysql', table)}"
    ddl = _text(session.fetch_all(f"SHOW CREATE TABLE {full_name}")[0][1])
    definitions = column_definitions(ddl)
    widths = {
        _text(r[0]): int(r[1])
        for r in session.fetch_all(
            "SELECT character_set_name, maxlen FROM information_schema.character_sets"
        )
    }
    columns: dict[str, ColumnInfo] = {}
    for r in session.fetch_all(
        "SELECT column_name, data_type, column_type, is_nullable, column_comment, "
        "character_set_name, extra FROM information_schema.columns "
        "WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position",
        (schema, table),
    ):
        name, data_type = _text(r[0]), _text(r[1]).lower()
        definition = definitions.get(name)
        if definition is None:
            raise DesignError(
                "table_not_readable", f"Não foi possível ler a definição da coluna {name}."
            )
        extra = _text(r[6]).upper()
        columns[name] = ColumnInfo(
            name=name,
            type=_text(r[2]),
            nullable=_text(r[3]).upper() == "YES",
            default=_shown_default(definition, data_type),
            comment=_text(r[4]) or None,
            generated="VIRTUAL GENERATED" in extra or "STORED GENERATED" in extra,
            auto_increment="AUTO_INCREMENT" in extra,
            definition=definition,
            char_bytes=widths.get(_text(r[5]), 1 if r[5] is None else 4),
        )
    _mysql_keys(session, schema, table, columns)
    indexes, kinds = _mysql_indexes(session, schema, table)
    for index in indexes:
        if index.is_primary:
            for name in index.columns:
                if column := columns.get(name):
                    column.is_primary = True
    mode = _text(session.fetch_all("SELECT @@SESSION.sql_mode")[0][0]).upper()
    blocked: Msg | None = None
    if _text(engine).lower() != "innodb":
        blocked = msg("not_innodb", engine=_text(engine))
    elif "partitioned" in _text(options).lower():
        blocked = msg("partitioned_table")
    version = session.server_version
    return TableInfo(
        "mysql",
        version.version,
        version.major,
        schema,
        table,
        None if rows is None else int(rows),
        None if size is None else int(size),
        list(columns.values()),
        indexes,
        blocked,
        strict="STRICT_TRANS_TABLES" in mode or "STRICT_ALL_TABLES" in mode,
        fulltext="FULLTEXT" in kinds,
        spatial="SPATIAL" in kinds,
    )


def _mysql_keys(session: Session, schema: str, table: str, columns: dict[str, ColumnInfo]) -> None:
    for r in session.fetch_all(
        "SELECT constraint_name, table_schema, table_name, column_name, referenced_table_schema, "
        "referenced_table_name, referenced_column_name FROM information_schema.key_column_usage "
        "WHERE referenced_table_name IS NOT NULL AND ((table_schema = %s AND table_name = %s) "
        "OR (referenced_table_schema = %s AND referenced_table_name = %s)) "
        "ORDER BY constraint_name, ordinal_position",
        (schema, table, schema, table),
    ):
        if (_text(r[1]), _text(r[2])) == (schema, table) and (column := columns.get(_text(r[3]))):
            column.is_foreign = True
            column.fk_constraint = _text(r[0])
        if (_text(r[4]), _text(r[5])) == (schema, table) and (column := columns.get(_text(r[6]))):
            column.referenced = True
            column.fk_constraint = column.fk_constraint or _text(r[0])


def _mysql_indexes(session: Session, schema: str, table: str) -> tuple[list[IndexInfo], set[str]]:
    found: dict[str, IndexInfo] = {}
    kinds: set[str] = set()
    for name, non_unique, column, sub_part, kind in session.fetch_all(
        "SELECT index_name, non_unique, column_name, sub_part, index_type "
        "FROM information_schema.statistics WHERE table_schema = %s AND table_name = %s "
        "ORDER BY index_name, seq_in_index",
        (schema, table),
    ):
        kinds.add(_text(kind))
        index = found.setdefault(
            _text(name),
            IndexInfo(_text(name), [], not int(non_unique), _text(name) == "PRIMARY"),
        )
        index.columns.append("(expressão)" if column is None else _text(column))
        index.plain = (
            index.plain and column is not None and sub_part is None and _text(kind) == "BTREE"
        )
    return list(found.values()), kinds


def read_table(
    session: Session, engine: Engine, schema: str, table: str, changes: Changes | None = None
) -> TableInfo:
    """Tudo o que o plano precisa saber da tabela; `DesignError` se ela não existe."""
    if engine == "postgresql":
        return _read_postgres(session, schema, table, changes)
    return _read_mysql(session, schema, table)


# --- o que a tela de edição recebe ----------------------------------------------------------------


class DesignColumn(TypedDict):
    name: str
    type: str
    nullable: bool
    default: str | None
    comment: str | None
    is_primary: bool
    is_foreign: bool
    referenced: bool
    generated: bool
    auto_increment: bool
    type_locked: Msg | None
    locked: Msg | None


class DesignIndex(TypedDict):
    name: str
    columns: list[str]
    is_unique: bool
    is_primary: bool


class TableDesign(TypedDict):
    engine: str
    version: str
    schema: str
    table: str
    rows_estimate: int | None
    bytes: int | None
    safe_mode: bool
    columns: list[DesignColumn]
    indexes: list[DesignIndex]
    type_suggestions: list[str]
    blocked: Msg | None


def type_lock(info: TableInfo, column: ColumnInfo) -> Msg | None:
    """Motivo de o tipo desta coluna não poder mudar (além da coluna toda bloqueada)."""
    if info.engine == "mysql" and column.fk_constraint:
        return msg("fk_column", constraint=column.fk_constraint)
    if column.views:
        return msg("view_column", views=", ".join(column.views))
    return None


def column_type(info: TableInfo, column: ColumnInfo) -> SqlType | None:
    """O tipo atual normalizado; None quando é um tipo que o app não sabe comparar."""
    try:
        return parse_type(info.engine, column.type)
    except UnsafeTextError:
        return None


def is_long_type(info: TableInfo, kind: SqlType | None) -> bool:
    """MySQL: TEXT, BLOB, JSON e geometria não entram num índice sem tamanho."""
    if info.engine != "mysql" or kind is None:
        return False
    return (
        family_of(kind) not in ("int", "decimal", "float", "date", "datetime", "time")
        and (kind.base.endswith(("text", "blob")) or kind.base == "json" or "geometry" in kind.base)
    ) or kind.base in ("point", "linestring", "polygon", "multipoint", "multipolygon")


def table_design(info: TableInfo, safe_mode: bool) -> TableDesign:
    columns: list[DesignColumn] = [
        {
            "name": c.name,
            "type": c.type,
            "nullable": c.nullable,
            "default": c.default,
            "comment": c.comment,
            "is_primary": c.is_primary,
            "is_foreign": c.is_foreign,
            "referenced": c.referenced,
            "generated": c.generated,
            "auto_increment": c.auto_increment,
            "type_locked": type_lock(info, c),
            "locked": msg("generated_column") if c.generated else None,
        }
        for c in info.columns
    ]
    return {
        "engine": info.engine,
        "version": info.version,
        "schema": info.schema,
        "table": info.table,
        "rows_estimate": info.rows_estimate,
        "bytes": info.bytes,
        "safe_mode": safe_mode,
        "columns": columns,
        "indexes": [
            {
                "name": i.name,
                "columns": i.columns,
                "is_unique": i.is_unique,
                "is_primary": i.is_primary,
            }
            for i in info.indexes
        ],
        "type_suggestions": MYSQL_SUGGESTIONS if info.engine == "mysql" else PG_SUGGESTIONS,
        "blocked": info.blocked,
    }
