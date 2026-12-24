"""Execução dos comandos do editor SQL, com resultado pronto para a interface."""

from __future__ import annotations

import datetime as dt
import decimal
import ipaddress
import json
import math
import time
import uuid
from collections.abc import Callable
from typing import Any, TypedDict

from dbcheckup.dbaccess import CommandSession, DbAccessError, ErrorKind
from dbcheckup.diagnostics import progress

DEFAULT_MAX_ROWS = 500
MAX_ROWS_LIMIT = 10_000
MAX_CELL_CHARS = 10_000


class StatementError(TypedDict):
    code: str
    message: str
    detail: str


class StatementResult(TypedDict):
    sql: str
    columns: list[str]
    rows: list[list[Any]]
    # linhas devolvidas (até max_rows) ou afetadas, quando o banco informa
    row_count: int
    truncated: bool
    duration_ms: int
    error: StatementError | None


class EditorRun(TypedDict):
    results: list[StatementResult]
    duration_ms: int
    # True quando um erro parou a execução antes do último comando
    stopped: bool
    # True quando o usuário apertou Parar
    cancelled: bool


_AS_TEXT = (
    decimal.Decimal,
    dt.timedelta,
    uuid.UUID,
    ipaddress.IPv4Address,
    ipaddress.IPv6Address,
    ipaddress.IPv4Network,
    ipaddress.IPv6Network,
)


def json_value(value: Any) -> Any:
    """Valor de uma célula em algo que o JSON aceita, sem perder o que o banco mostrou."""
    if value is None or isinstance(value, bool | int):
        result: Any = value
    elif isinstance(value, float):
        finite = not (math.isnan(value) or math.isinf(value))
        result = value if finite else str(value)
    elif isinstance(value, dt.datetime | dt.date | dt.time):
        result = value.isoformat()
    elif isinstance(value, bytes | bytearray | memoryview):
        result = "\\x" + bytes(value)[: MAX_CELL_CHARS // 2].hex()
    elif isinstance(value, dict | list | tuple):
        result = json.dumps(value, ensure_ascii=False, default=str)
    elif isinstance(value, set | frozenset):
        result = ",".join(sorted(str(v) for v in value))
    elif isinstance(value, _AS_TEXT):
        result = str(value)
    else:
        result = str(value)
    return result[:MAX_CELL_CHARS] if isinstance(result, str) else result


Refuse = Callable[[str], "StatementError | None"]


def _failed(sql: str, error: StatementError, duration_ms: int) -> StatementResult:
    return {
        "sql": sql,
        "columns": [],
        "rows": [],
        "row_count": 0,
        "truncated": False,
        "duration_ms": duration_ms,
        "error": error,
    }


def run_statements(  # noqa: PLR0913, PLR0917
    session: CommandSession,
    statements: list[str],
    max_rows: int = DEFAULT_MAX_ROWS,
    refuse: Refuse | None = None,
    before: Callable[[int, str], bool] | None = None,
    after: Callable[[int, StatementResult], None] | None = None,
) -> EditorRun:
    """Roda cada comando em ordem e para no primeiro erro.

    `refuse(sql)` devolve um erro para o comando que nem deve ir ao banco (escrita com o modo
    seguro ligado); ele entra no resultado como erro e para a execução.
    `before(posição, sql)` é chamado antes de cada comando; False faz ele e os seguintes não
    rodarem. `after(posição, resultado)` recebe o resultado de cada comando que rodou.

    A queda da conexão (`CONNECTION_LOST`) não vira resultado: sobe, para a ponte desligar a
    conexão. Com o Parar, o comando em curso volta como erro `cancelled` e os seguintes
    nem vão ao banco.
    """
    max_rows = max(1, min(int(max_rows), MAX_ROWS_LIMIT))
    started = time.monotonic()
    results: list[StatementResult] = []
    stopped = False
    tracked = progress.current()
    for index, sql in enumerate(statements):
        if tracked is not None and tracked.cancelled:
            stopped = True
            break
        if before is not None and not before(index, sql):
            break
        t0 = time.monotonic()
        if tracked is not None:
            tracked.begin_command(sql, index + 1, len(statements))
        refused = refuse(sql) if refuse else None
        if refused is not None:
            results.append(_failed(sql, refused, 0))
            stopped = index < len(statements) - 1
            break
        try:
            # uma linha a mais diz se o resultado foi cortado
            result = session.run(sql, max_rows + 1)
        except DbAccessError as exc:
            if exc.kind == ErrorKind.CONNECTION_LOST:
                raise
            error: StatementError = {
                "code": exc.kind,
                "message": exc.message,
                "detail": exc.detail,
            }
            results.append(_failed(sql, error, int((time.monotonic() - t0) * 1000)))
            if after is not None:
                after(index, results[-1])
            stopped = index < len(statements) - 1
            break
        rows = result.rows
        affected = result.row_count
        results.append(
            {
                "sql": sql,
                "columns": list(result.columns),
                "rows": [[json_value(v) for v in row] for row in rows[:max_rows]],
                "row_count": len(rows) if result.columns else int(affected or 0),
                "truncated": len(rows) > max_rows,
                "duration_ms": int((time.monotonic() - t0) * 1000),
                "error": None,
            }
        )
        if after is not None:
            after(index, results[-1])
    cancelled = (tracked is not None and tracked.cancelled) or any(
        r["error"] is not None and r["error"]["code"] == ErrorKind.CANCELLED for r in results
    )
    return {
        "results": results,
        "duration_ms": int((time.monotonic() - started) * 1000),
        "stopped": stopped,
        "cancelled": cancelled,
    }
