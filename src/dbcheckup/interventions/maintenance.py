"""Antes e depois das manutenções de tabela: o que ANALYZE, VACUUM e OPTIMIZE mudaram.

Lê o estado da tabela antes e depois do comando, por uma sessão somente leitura, e devolve cada
campo com o valor antes, o valor depois e se mudou. Os textos em linguagem simples ficam na
interface; aqui só vão os dados e o tipo da manutenção.
"""

from __future__ import annotations

import contextlib
import datetime as dt
from decimal import Decimal
from typing import Any, Literal, TypedDict

from dbcheckup.dbaccess.base import DbAccessError, Session

Kind = Literal["analyze", "vacuum", "optimize"]

# id da intervenção -> tipo da manutenção
MAINTENANCE: dict[str, Kind] = {
    "postgresql.tables.analyze": "analyze",
    "postgresql.tables.vacuum": "vacuum",
    "mysql.tables.analyze": "analyze",
    "mysql.tables.optimize": "optimize",
}

_PG = """
SELECT s.last_analyze, s.last_autoanalyze, s.last_vacuum, s.last_autovacuum,
       s.n_mod_since_analyze, s.n_dead_tup, s.n_live_tup, c.reltuples::bigint,
       pg_catalog.pg_total_relation_size(c.oid)
FROM pg_catalog.pg_class c
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
LEFT JOIN pg_catalog.pg_stat_user_tables s ON s.relid = c.oid
WHERE n.nspname = %s AND c.relname = %s
"""
_PG_FIELDS = (
    "last_analyze",
    "last_autoanalyze",
    "last_vacuum",
    "last_autovacuum",
    "n_mod_since_analyze",
    "n_dead_tup",
    "n_live_tup",
    "reltuples",
    "size_bytes",
)

_MY_STATS = """
SELECT DATE_FORMAT(last_update, '%%Y-%%m-%%dT%%H:%%i:%%s'), n_rows
FROM mysql.innodb_table_stats WHERE database_name = %s AND table_name = %s
"""
_MY_TABLE = """
SELECT table_rows, data_length + index_length, data_free
FROM information_schema.tables WHERE table_schema = %s AND table_name = %s
"""
_MY_FIELDS = ("stats_last_update", "stats_n_rows", "table_rows", "size_bytes", "data_free")


class FieldChange(TypedDict):
    field: str
    before: str | int | None
    after: str | int | None
    changed: bool


class MaintenanceReport(TypedDict):
    kind: Kind
    engine: str
    schema: str
    table: str
    available: bool
    changes: list[FieldChange]
    # quantos campos mudaram: 0 = nada mudou de forma visível
    changed: int


def _plain(value: Any) -> str | int | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value.replace(microsecond=0, tzinfo=None).isoformat()
    if isinstance(value, Decimal | int):
        return int(value)
    return str(value)


def read_state(
    session: Session, engine: str, schema: str, table: str
) -> dict[str, str | int | None] | None:
    """Estado da tabela relevante para a manutenção; None se a tabela ou a permissão faltar."""
    try:
        if engine == "postgresql":
            rows = session.fetch_all(_PG, (schema, table))
            if not rows:
                return None
            return dict(zip(_PG_FIELDS, map(_plain, rows[0]), strict=True))
        # o MySQL guarda em cache as estatísticas de information_schema: lê sempre as atuais
        with contextlib.suppress(DbAccessError):
            session.fetch_all("SET SESSION information_schema_stats_expiry = 0")
        table_row = session.fetch_all(_MY_TABLE, (schema, table))
        if not table_row:
            return None
        try:
            stats = session.fetch_all(_MY_STATS, (schema, table))
        except DbAccessError:
            stats = []
        stats_row = stats[0] if stats else (None, None)
        values = [stats_row[0], stats_row[1], *table_row[0]]
        return dict(zip(_MY_FIELDS, map(_plain, values), strict=True))
    except DbAccessError:
        return None


def compare(
    kind: Kind,
    engine: str,
    target: tuple[str, str],
    before: dict[str, str | int | None] | None,
    after: dict[str, str | int | None] | None,
) -> MaintenanceReport:
    """Junta o estado antes e depois, campo a campo. `target` é (schema, tabela)."""
    schema, table = target
    if before is None or after is None:
        return {
            "kind": kind,
            "engine": engine,
            "schema": schema,
            "table": table,
            "available": False,
            "changes": [],
            "changed": 0,
        }
    changes: list[FieldChange] = [
        {
            "field": name,
            "before": before.get(name),
            "after": after.get(name),
            "changed": before.get(name) != after.get(name),
        }
        for name in after
    ]
    return {
        "kind": kind,
        "engine": engine,
        "schema": schema,
        "table": table,
        "available": True,
        "changes": changes,
        "changed": sum(1 for c in changes if c["changed"]),
    }
