"""Execução do plano: um comando por vez, para no primeiro erro. Sem transação."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Literal, TypedDict

from dbcheckup.altertable.model import Msg, Statement, msg
from dbcheckup.dbaccess import DbAccessError, ErrorKind, Session
from dbcheckup.editor.edit import quote_ident

#: MySQL ER_LOCK_WAIT_TIMEOUT e PostgreSQL lock_not_available
LOCK_TIMEOUT_CODES = ("1205", "55P03")


class RunStep(TypedDict):
    sql: str
    result: str
    duration_ms: int
    error: str | None


class LeftoverIndex(TypedDict):
    name: str
    drop_sql: str


@dataclass
class Outcome:
    status: Literal["ok", "error", "cancelled"] = "ok"
    steps: list[RunStep] = field(default_factory=list)
    failed_index: int | None = None
    msg: Msg | None = None


def execute(
    session: Session,
    statements: Sequence[Statement],
    lock_wait_s: int,
    cancelled: Callable[[], bool],
    begin: Callable[[str, int, int], None] = lambda sql, number, total: None,
) -> Outcome:
    out = Outcome()
    for number, statement in enumerate(statements):
        sql = statement["sql"]
        if cancelled():
            out.status, out.failed_index, out.msg = "cancelled", number, msg("stopped")
            return out
        begin(sql, number + 1, len(statements))
        started = time.monotonic()
        error: DbAccessError | None = None
        try:
            session.fetch_all(sql)
        except DbAccessError as exc:
            error = exc
        out.steps.append(
            {
                "sql": sql,
                "result": "" if error else "ok",
                "duration_ms": int((time.monotonic() - started) * 1000),
                "error": None if error is None else error.detail or error.message,
            }
        )
        if error is None:
            continue
        out.failed_index = number
        if error.code in LOCK_TIMEOUT_CODES:
            out.status, out.msg = "error", msg("lock_timeout", seconds=lock_wait_s)
        elif error.kind == ErrorKind.CANCELLED or cancelled():
            out.status, out.msg = "cancelled", msg("stopped")
        else:
            out.status = "error"
        return out
    return out


def leftover_index(
    session: Session, schema: str, table: str, statement: Statement
) -> LeftoverIndex | None:
    """PostgreSQL: um `CONCURRENTLY` que falhou ou foi parado deixa o índice inválido."""
    if msg("concurrent_index") not in statement["notes"]:
        return None
    name = statement["subject"]
    relation = f"{quote_ident('postgresql', schema)}.{quote_ident('postgresql', table)}"
    found = session.fetch_all(
        "SELECT 1 FROM pg_catalog.pg_index i JOIN pg_catalog.pg_class c ON c.oid = i.indexrelid "
        "WHERE i.indrelid = to_regclass(%s) AND c.relname = %s AND NOT i.indisvalid",
        (relation, name),
    )
    if not found:
        return None
    index = f"{quote_ident('postgresql', schema)}.{quote_ident('postgresql', name)}"
    return {"name": name, "drop_sql": f"DROP INDEX CONCURRENTLY {index}"}
