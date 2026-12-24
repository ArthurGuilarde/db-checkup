"""Verificação antes de executar: os dados cabem no tipo novo? Há transação aberta na tabela?

Só leitura, cada consulta com tempo limite curto. O que não der tempo (ou o banco não deixar)
vira `not_checked`, nunca erro: a verificação ajuda a decidir, não impede a tela de abrir.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Literal

from dbcheckup.altertable.model import (
    BlockingSession,
    Changes,
    CheckItem,
    DesignCheck,
    Msg,
    NewIndex,
    TableInfo,
    msg,
)
from dbcheckup.altertable.plan import (
    ColumnPlan,
    related_tables,
    resolve_columns,
    resolve_indexes,
)
from dbcheckup.altertable.types import (
    SqlType,
    decimal_shape,
    family_of,
    fsp,
    int_range,
    string_limit,
)
from dbcheckup.dbaccess import DbAccessError, ErrorKind, Session
from dbcheckup.editor.edit import quote_ident, quote_value

CHECK_TIMEOUT_S = 10
CHECK_TIMEOUT_MS = CHECK_TIMEOUT_S * 1000
#: PostgreSQL 16 tem `pg_input_is_valid`, que testa a conversão sem dar erro
PG_INPUT_CHECK_MAJOR = 16

_INT_TEXT = r"^\s*[+-]?\d+\s*$"
_PG_NUMBER_TEXT = r"^\s*[+-]?(\d+(\.\d*)?|\.\d+)\s*$"
_MY_NUMBER_TEXT = "^ *[+-]?([0-9]+([.][0-9]*)?|[.][0-9]+) *$"


Level = Literal["ok", "warn", "error"]


def _item(level: Level, message: Msg) -> CheckItem:
    return {"level": level, "msg": message}


def _full_name(info: TableInfo) -> str:
    return f"{quote_ident(info.engine, info.schema)}.{quote_ident(info.engine, info.table)}"


def _fetch(session: Session, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    set_timeout = getattr(session, "set_statement_timeout", None)
    if callable(set_timeout):
        set_timeout(CHECK_TIMEOUT_MS)
    return session.fetch_all(sql, params)


def _not_checked(column: str, exc: DbAccessError) -> CheckItem:
    if exc.kind == ErrorKind.CONNECTION_LOST:
        raise exc
    seconds = CHECK_TIMEOUT_S if exc.kind == ErrorKind.TIMEOUT else 0
    return _item("warn", msg("not_checked", column=column, seconds=seconds))


# --- condições: o que não cabe e o que seria arredondado ------------------------------------------


def _mysql_conditions(  # noqa: PLR0911, PLR0912 - uma regra por tipo de destino
    column: str, old: SqlType, new: SqlType
) -> tuple[str | None, str | None] | None:
    """(não cabe, seria arredondado ou cortado); None quando o app não sabe conferir."""
    source, target = family_of(old), family_of(new)
    text = source == "string"
    if target == "string":
        if new.base in ("enum", "set"):
            if new.base == "set":
                return None
            values = ", ".join(quote_value("mysql", a[1:-1].replace("''", "'")) for a in new.args)
            return f"{column} NOT IN ({values})", None
        limit, in_bytes = string_limit(new)
        if limit is None:
            return None, None
        return f"{'LENGTH' if in_bytes else 'CHAR_LENGTH'}({column}) > {limit}", None
    not_number = f"{column} NOT REGEXP '{_MY_NUMBER_TEXT}'"
    if target == "int":
        low, high = int_range(new)
        outside = f"ROUND({column}) NOT BETWEEN {low} AND {high}"
        if text:
            return f"{not_number} OR {outside}", f"{column} REGEXP '[.][0-9]*[1-9]'"
        if source not in ("int", "decimal", "float"):
            return None
        return outside, None if source == "int" else f"{column} <> ROUND({column})"
    if target == "decimal" and (shape := decimal_shape(new)):
        if not (text or source in ("int", "decimal", "float")):
            return None
        precision, scale = shape
        outside = f"ABS(ROUND({column}, {scale})) >= POW(10, {precision - scale})"
        if text:
            outside = f"{not_number} OR {outside}"
        rounded = None if source == "int" else f"ROUND({column}, {scale}) <> {column}"
        if new.unsigned:
            outside = f"{outside} OR {column} < 0"
        return outside, rounded
    if target in ("date", "datetime", "time") and source in ("string", "datetime", "time"):
        invalid = f"{column} IS NOT NULL AND CAST({column} AS DATETIME) IS NULL" if text else None
        if target == "date":
            return invalid, f"TIME({column}) <> '00:00:00'"
        if target == "time":
            if source == "datetime":
                return None, f"{column} IS NOT NULL"
            return (
                None if text else (None, f"CAST({column} AS TIME({fsp('mysql', new)})) <> {column}")
            )
        if new.base == "timestamp" and old.base != "timestamp":
            invalid = f"{column} < '1970-01-02' OR {column} > '2038-01-18'"
        return invalid, f"CAST({column} AS DATETIME({fsp('mysql', new)})) <> {column}"
    return None


def _pg_conditions(  # noqa: PLR0911, PLR0912 - uma regra por tipo de destino
    column: str, old: SqlType, new: SqlType, new_sql: str, major: int
) -> tuple[str | None, str | None] | None:
    source, target = family_of(old), family_of(new)
    text = source == "string"
    valid = (
        f"pg_input_is_valid({column}::text, {quote_value('postgresql', new_sql)})"
        if major >= PG_INPUT_CHECK_MAJOR
        else None
    )
    if target == "string" and not new.array:
        limit, _ = (None, False) if new.base == "text" else string_limit(new)
        return (None if limit is None else f"char_length({column}::text) > {limit}"), None
    if target == "int":
        low, high = int_range(new)
        if text:
            return (
                f"CASE WHEN {column} ~ '{_INT_TEXT}' THEN {column}::numeric "
                f"NOT BETWEEN {low} AND {high} ELSE {column} IS NOT NULL END",
                None,
            )
        if source not in ("int", "decimal", "float"):
            return None
        outside = f"round({column}::numeric) NOT BETWEEN {low} AND {high}"
        return (
            outside,
            None if source == "int" else f"{column}::numeric <> round({column}::numeric)",
        )
    if target == "decimal" and (shape := decimal_shape(new)):
        precision, scale = shape
        number = f"{column}::numeric"
        outside = f"abs(round({number}, {scale})) >= 10::numeric ^ {precision - scale}"
        rounded = f"round({number}, {scale}) <> {number}"
        if text:
            guard = f"CASE WHEN {column} ~ '{_PG_NUMBER_TEXT}' THEN "
            return (
                f"{guard}{outside} ELSE {column} IS NOT NULL END",
                f"{guard}{rounded} ELSE false END",
            )
        return (outside, rounded) if source in ("int", "decimal", "float") else None
    if target == "bool" and source == "int":
        return None, f"{column} NOT IN (0, 1)"
    if source == "datetime" and target == "date":
        return None, f"{column} <> date_trunc('day', {column})"
    if source == "datetime" and target == "time":
        return None, f"{column} IS NOT NULL"
    if source == target and target in ("datetime", "time"):
        if old.base.endswith("with time zone") and not new.base.endswith("with time zone"):
            return None, f"{column} IS NOT NULL"
        return None, f"{column} <> {column}::{new_sql}"
    if valid is None:
        return None
    invalid = f"{column} IS NOT NULL AND NOT {valid}"
    if text and target == "date":
        stamp = f"{column}::text::timestamp"
        return invalid, (
            f"CASE WHEN pg_input_is_valid({column}::text, 'timestamp') "
            f"THEN {stamp} <> date_trunc('day', {stamp}) ELSE false END"
        )
    return invalid, None


def _refused(info: TableInfo) -> Level:
    """Sem STRICT o MySQL troca o valor em vez de recusar: é aviso, não erro."""
    return "warn" if info.engine == "mysql" and not info.strict else "error"


def _check_type(session: Session, info: TableInfo, plan: ColumnPlan) -> list[CheckItem]:
    name = plan.column.name
    old, new = plan.old_type, plan.new_type
    if not plan.risks:
        return [_item("ok", msg("fits", column=name))]
    column = quote_ident(info.engine, name)
    conditions = None
    if old is not None and new is not None:
        conditions = (
            _mysql_conditions(column, old, new)
            if info.engine == "mysql"
            else _pg_conditions(column, old, new, str(plan.new_type_sql), info.major)
        )
    if conditions is None:
        return [_item("warn", msg("not_checked", column=name, seconds=0))]
    if conditions == (None, None):
        return [_item("ok", msg("fits", column=name))]
    counts = []
    for condition in conditions:
        if condition is None:
            counts.append("0")
        elif info.engine == "mysql":
            counts.append(f"SUM(CASE WHEN {condition} THEN 1 ELSE 0 END)")
        else:
            counts.append(f"count(*) FILTER (WHERE {condition})")
    try:
        row = _fetch(session, f"SELECT {counts[0]}, {counts[1]} FROM {_full_name(info)}")[0]
    except DbAccessError as exc:
        return [_not_checked(name, exc)]
    outside, rounded = int(row[0] or 0), int(row[1] or 0)
    items = []
    if outside:
        items.append(_item(_refused(info), msg("does_not_fit", column=name, count=outside)))
    if rounded:
        items.append(_item("warn", msg("would_round", column=name, count=rounded)))
    return items or [_item("ok", msg("fits", column=name))]


def _check_nulls(session: Session, info: TableInfo, plan: ColumnPlan) -> CheckItem:
    name = plan.column.name
    sql = f"SELECT COUNT(*) FROM {_full_name(info)} WHERE {quote_ident(info.engine, name)} IS NULL"
    try:
        count = int(_fetch(session, sql)[0][0])
    except DbAccessError as exc:
        return _not_checked(name, exc)
    if not count:
        return _item("ok", msg("no_nulls", column=name))
    return _item(_refused(info), msg("has_nulls", column=name, count=count))


def _check_unique(session: Session, info: TableInfo, index: NewIndex) -> CheckItem:
    columns = [quote_ident(info.engine, name) for name, _ in index.columns]
    filled = " AND ".join(f"{c} IS NOT NULL" for c in columns)
    sql = (
        f"SELECT COUNT(*) FROM (SELECT 1 AS d FROM {_full_name(info)} WHERE {filled} "
        f"GROUP BY {', '.join(columns)} HAVING COUNT(*) > 1) repeated"
    )
    try:
        count = int(_fetch(session, sql)[0][0])
    except DbAccessError as exc:
        return _not_checked(", ".join(name for name, _ in index.columns), exc)
    if count:
        return _item("error", msg("duplicates", index=index.name, count=count))
    return _item("ok", msg("no_duplicates", index=index.name))


# --- transações abertas na tabela -----------------------------------------------------------------

_MY_HOLDERS = """
SELECT t.PROCESSLIST_ID, t.PROCESSLIST_USER,
       COALESCE(TIMESTAMPDIFF(SECOND, x.trx_started, NOW()), t.PROCESSLIST_TIME)
FROM performance_schema.metadata_locks m
JOIN performance_schema.threads t ON t.THREAD_ID = m.OWNER_THREAD_ID
LEFT JOIN information_schema.innodb_trx x ON x.trx_mysql_thread_id = t.PROCESSLIST_ID
WHERE m.OBJECT_TYPE = 'TABLE' AND m.OBJECT_SCHEMA = %s AND m.OBJECT_NAME = %s
  AND m.LOCK_STATUS = 'GRANTED' AND t.PROCESSLIST_ID <> CONNECTION_ID()
"""

_PG_HOLDERS = """
SELECT DISTINCT a.pid, a.usename, EXTRACT(EPOCH FROM now() - a.xact_start)
FROM pg_catalog.pg_locks l
JOIN pg_catalog.pg_stat_activity a ON a.pid = l.pid
WHERE l.locktype = 'relation' AND l.relation = to_regclass(%s) AND l.granted
  AND l.database = (SELECT oid FROM pg_catalog.pg_database WHERE datname = current_database())
  AND a.pid <> pg_backend_pid()
"""


def _holders(session: Session, info: TableInfo) -> tuple[list[tuple[Any, ...]], bool]:
    """Quem segura a tabela e se deu para ver tudo."""
    if info.engine == "postgresql":
        rows = _fetch(session, _PG_HOLDERS, (_full_name(info),))
        # sem pg_read_all_stats o início da transação dos outros vem vazio
        return rows, all(r[2] is not None for r in rows)
    enabled = _fetch(
        session,
        "SELECT ENABLED FROM performance_schema.setup_instruments "
        "WHERE NAME = 'wait/lock/metadata/sql/mdl'",
    )
    if not enabled or str(enabled[0][0]).upper() != "YES":
        return [], False
    return _fetch(session, _MY_HOLDERS, (info.schema, info.table)), True


def _open_transactions(
    session: Session, info: TableInfo, own_pids: Iterable[int]
) -> tuple[list[CheckItem], list[BlockingSession]]:
    unknown = _item("warn", msg("sessions_unknown"))
    try:
        rows, complete = _holders(session, info)
    except DbAccessError as exc:
        if exc.kind == ErrorKind.CONNECTION_LOST:
            raise
        return [unknown], []
    own = set(own_pids)
    found: dict[int, BlockingSession] = {}
    for pid, user, seconds in rows:
        if pid is None or int(pid) in own:
            continue
        found[int(pid)] = {
            "pid": int(pid),
            "user": str(user or ""),
            "seconds": max(0, int(seconds or 0)),
        }
    sessions = sorted(found.values(), key=lambda s: -s["seconds"])
    items = [] if complete else [unknown]
    if sessions:
        message = msg("open_transactions", count=len(sessions), seconds=sessions[0]["seconds"])
        items.append(_item("warn", message))
    elif complete:
        items.append(_item("ok", msg("no_open_transactions")))
    return items, sessions


_PG_RELATED = """
SELECT DISTINCT n.nspname || '.' || c.relname, a.pid, EXTRACT(EPOCH FROM now() - a.xact_start)
FROM pg_catalog.pg_locks l
JOIN pg_catalog.pg_stat_activity a ON a.pid = l.pid
JOIN pg_catalog.pg_class c ON c.oid = l.relation
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
WHERE l.locktype = 'relation' AND l.granted AND n.nspname || '.' || c.relname = ANY(%s)
  AND l.database = (SELECT oid FROM pg_catalog.pg_database WHERE datname = current_database())
  AND a.pid <> pg_backend_pid()
"""


def _related_transactions(
    session: Session, tables: list[str], own_pids: Iterable[int]
) -> list[CheckItem]:
    """Quem segura a tabela do outro lado da chave estrangeira também faz o comando esperar."""
    try:
        rows = _fetch(session, _PG_RELATED, (tables,))
    except DbAccessError as exc:
        if exc.kind == ErrorKind.CONNECTION_LOST:
            raise
        return [_item("warn", msg("sessions_unknown"))]
    own = set(own_pids)
    found = [r for r in rows if int(r[1]) not in own]
    if not found:
        return []
    return [
        _item(
            "warn",
            msg(
                "open_transactions_related",
                tables=", ".join(sorted({str(r[0]) for r in found})),
                count=len({int(r[1]) for r in found}),
                seconds=max(0, *(int(r[2] or 0) for r in found)),
            ),
        )
    ]


def check_design(
    session: Session, info: TableInfo, changes: Changes, own_pids: Iterable[int] = ()
) -> DesignCheck:
    columns, _ = resolve_columns(info, changes)
    indexes, _, _ = resolve_indexes(info, changes, columns)
    items: list[CheckItem] = []
    if info.blocked is None:
        for plan in columns:
            if plan.new_type is not None:
                items += _check_type(session, info, plan)
            if plan.nullable is False:
                items.append(_check_nulls(session, info, plan))
        items += [_check_unique(session, info, i) for i in indexes if i.unique]
        typed = [p for p in columns if p.new_type is not None]
        if typed and not any(p.column.fk_constraint for p in typed):
            items.append(_item("ok", msg("fk_free")))
    more, sessions = _open_transactions(session, info, own_pids)
    related = related_tables(columns) if info.blocked is None else []
    if related:
        found = _related_transactions(session, related, own_pids)
        more += [item for item in found if item not in more]
    return {"items": items + more, "sessions": sessions}
