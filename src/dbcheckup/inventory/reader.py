"""Consultas de inventário por banco. Só leitura, com o tempo limite da sessão.

Números de uso são **linhas lidas** nos dois bancos, para a tela comparar igual:
- PostgreSQL: `seq_tup_read` / `idx_tup_fetch` (tabela) e `idx_tup_read` (índice), desde o
  último reset das estatísticas;
- MySQL: `count_read` de `performance_schema.table_io_waits_summary_by_index_usage`, desde que o
  servidor ligou.
O tamanho de cada índice no MySQL vem de `mysql.innodb_index_stats`, que pede permissão no schema
`mysql`; sem ela o inventário segue sem esse tamanho (`index_sizes_available` falso).
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Mapping
from typing import Any, TypedDict

from dbcheckup.dbaccess import DbAccessError, ErrorKind, Session
from dbcheckup.inventory.usage import (
    DEFAULT_ACTIVE_DAYS,
    DEFAULT_INACTIVITY_DAYS,
    classify_usage,
)

log = logging.getLogger(__name__)

# o PostgreSQL 16 passou a guardar a data do último acesso (last_seq_scan, last_idx_scan)
PG_LAST_USE_MAJOR = 16
MAX_TABLES = 2000
MAX_INDEXES = 5000


class TableInfo(TypedDict):
    schema: str
    name: str
    estimated_rows: int
    data_bytes: int
    index_bytes: int
    total_bytes: int
    full_scan_rows: int
    index_rows: int
    has_primary_key: bool
    index_count: int
    # MySQL: espaço livre preso na tabela (DATA_FREE) e idade das estatísticas do
    # otimizador; None onde o dado não existe (PostgreSQL, tabela sem InnoDB, sem permissão)
    free_bytes: int | None
    free_pct: float | None
    stats_updated_at: str | None
    stats_age_days: int | None
    # uso recente: último acesso (leitura por varredura ou índice), data e dias; None quando
    # o servidor não informa ou o objeto nunca foi usado desde o início das estatísticas
    last_used_at: str | None
    last_used_days: int | None
    inserts: int | None
    updates: int | None
    deletes: int | None
    usage_status: str
    # dias de observação por trás de "sem uso" (MySQL); None quando vale o início das
    # estatísticas do inventário (PostgreSQL) ou há uso registrado
    usage_window_days: int | None


class IndexInfo(TypedDict):
    schema: str
    table: str
    name: str
    columns: str
    is_primary: bool
    is_unique: bool
    bytes: int | None
    rows_read: int
    # sustenta chave primária ou constraint (UNIQUE, exclusão): o app não oferece apagar
    backs_constraint: bool
    # comando para recriar o índice, mostrado antes de apagar
    definition: str
    # uso recente, como nas tabelas
    last_used_at: str | None
    last_used_days: int | None
    usage_status: str
    usage_window_days: int | None


class Inventory(TypedDict):
    engine: str
    stats_since: str | None
    tables: list[TableInfo]
    indexes: list[IndexInfo]
    index_sizes_available: bool
    # MySQL: false sem permissão em mysql.innodb_table_stats (estatísticas das tabelas)
    table_stats_available: bool
    # há quantos dias as estatísticas de uso começaram (reset no PostgreSQL, início do servidor no
    # MySQL) e se o servidor informa a data do último uso (PostgreSQL 16+)
    stats_since_days: int | None
    usage_supported: bool
    # MySQL: "building" enquanto há poucas leituras guardadas; "unavailable" sem permissão
    usage_note: str | None
    # dias entre a leitura guardada mais antiga do ciclo atual do servidor e hoje
    usage_history_days: int | None
    truncated: bool


class NotReadOnlyError(Exception):
    """O inventário só roda em sessão somente leitura."""


# PostgreSQL 16+ guarda a data do último acesso; antes disso as colunas ficam vazias
_PG_LAST_TABLE = "greatest(s.last_seq_scan, s.last_idx_scan)"
_PG_LAST_INDEX = "s.last_idx_scan"


def _pg_last_used(column: str, supported: bool) -> tuple[str, str]:
    if not supported:
        return "NULL::text", "NULL::int"
    return (
        f"to_char({column}, 'YYYY-MM-DD HH24:MI')",
        f"floor(extract(epoch FROM now() - {column}) / 86400)::int",
    )


_PG_TABLES = """
SELECT s.schemaname, s.relname, greatest(c.reltuples, 0)::bigint, pg_relation_size(s.relid),
       pg_indexes_size(s.relid), pg_total_relation_size(s.relid), coalesce(s.seq_tup_read, 0),
       coalesce(s.idx_tup_fetch, 0),
       EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k
               WHERE k.conrelid = s.relid AND k.contype = 'p'),
       (SELECT count(*) FROM pg_catalog.pg_index i WHERE i.indrelid = s.relid),
       NULL, NULL,
       {last_used}, {last_used_days}, s.n_tup_ins, s.n_tup_upd, s.n_tup_del
FROM pg_catalog.pg_stat_user_tables s JOIN pg_catalog.pg_class c ON c.oid = s.relid
ORDER BY pg_total_relation_size(s.relid) DESC, s.schemaname, s.relname
LIMIT {max_tables}
"""

_PG_INDEXES = """
SELECT s.schemaname, s.relname, s.indexrelname,
       (SELECT string_agg(pg_get_indexdef(s.indexrelid, k, true), ', ' ORDER BY k)
          FROM generate_series(1, i.indnkeyatts) AS k),
       i.indisprimary, i.indisunique, pg_relation_size(s.indexrelid), coalesce(s.idx_tup_read, 0),
       EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k
               WHERE k.conindid = s.indexrelid AND k.conrelid = s.relid),
       pg_get_indexdef(s.indexrelid) || ';',
       {last_used}, {last_used_days}
FROM pg_catalog.pg_stat_user_indexes s JOIN pg_catalog.pg_index i ON i.indexrelid = s.indexrelid
ORDER BY pg_relation_size(s.indexrelid) DESC, s.schemaname, s.indexrelname
LIMIT {max_indexes}
"""


def _pg_tables_sql(supported: bool) -> str:
    at, days = _pg_last_used(_PG_LAST_TABLE, supported)
    return _PG_TABLES.format(last_used=at, last_used_days=days, max_tables=MAX_TABLES + 1)


def _pg_indexes_sql(supported: bool) -> str:
    at, days = _pg_last_used(_PG_LAST_INDEX, supported)
    return _PG_INDEXES.format(last_used=at, last_used_days=days, max_indexes=MAX_INDEXES + 1)


_PG_SINCE = """
SELECT coalesce(d.stats_reset, pg_postmaster_start_time())::date::text
FROM pg_catalog.pg_stat_database d WHERE d.datname = current_database()
"""

_MY_SYSTEM = "('mysql', 'information_schema', 'performance_schema', 'sys')"

_MY_TABLES = f"""
SELECT t.table_schema, t.table_name, COALESCE(t.table_rows, 0), COALESCE(t.data_length, 0),
       COALESCE(t.index_length, 0), COALESCE(t.data_length, 0) + COALESCE(t.index_length, 0),
       COALESCE(f.full_rows, 0), COALESCE(f.index_rows, 0),
       EXISTS (SELECT 1 FROM information_schema.table_constraints k
               WHERE k.table_schema = t.table_schema AND k.table_name = t.table_name
                 AND k.constraint_type = 'PRIMARY KEY'),
       (SELECT COUNT(DISTINCT s.index_name) FROM information_schema.statistics s
         WHERE s.table_schema = t.table_schema AND s.table_name = t.table_name),
       t.data_free, t.engine
FROM information_schema.tables t
LEFT JOIN (SELECT object_schema, object_name,
                  SUM(CASE WHEN index_name IS NULL THEN count_read ELSE 0 END) AS full_rows,
                  SUM(CASE WHEN index_name IS NOT NULL THEN count_read ELSE 0 END) AS index_rows
             FROM performance_schema.table_io_waits_summary_by_index_usage io
            GROUP BY object_schema, object_name) f
  ON f.object_schema = t.table_schema AND f.object_name = t.table_name
WHERE t.table_type = 'BASE TABLE' AND t.table_schema NOT IN {_MY_SYSTEM}
ORDER BY COALESCE(t.data_length, 0) + COALESCE(t.index_length, 0) DESC, t.table_schema, t.table_name
LIMIT {MAX_TABLES + 1}
"""

_MY_INDEXES = f"""
SELECT s.table_schema, s.table_name, s.index_name,
       GROUP_CONCAT(s.column_name ORDER BY s.seq_in_index SEPARATOR ', '),
       s.index_name = 'PRIMARY', MIN(s.non_unique) = 0, COALESCE(MAX(u.count_read), 0)
FROM information_schema.statistics s
LEFT JOIN performance_schema.table_io_waits_summary_by_index_usage u
  ON u.object_schema = s.table_schema AND u.object_name = s.table_name
 AND u.index_name = s.index_name
WHERE s.table_schema NOT IN {_MY_SYSTEM}
GROUP BY s.table_schema, s.table_name, s.index_name
ORDER BY s.table_schema, s.table_name, s.index_name
LIMIT {MAX_INDEXES + 1}
"""

_MY_INDEX_COLUMNS = f"""
SELECT s.table_schema, s.table_name, s.index_name, s.column_name, s.expression, s.sub_part,
       s.collation, s.non_unique, s.index_type, s.is_visible
FROM information_schema.statistics s
WHERE s.table_schema NOT IN {_MY_SYSTEM}
ORDER BY s.table_schema, s.table_name, s.index_name, s.seq_in_index
"""

# estatísticas do otimizador por tabela (InnoDB); pede permissão no schema `mysql`
_MY_TABLE_STATS = """
SELECT database_name, table_name, DATE_FORMAT(last_update, '%Y-%m-%dT%H:%i:%s'),
       TIMESTAMPDIFF(DAY, last_update, NOW())
FROM mysql.innodb_table_stats
"""

_MY_INDEX_SIZES = """
SELECT database_name, table_name, index_name, stat_value * @@innodb_page_size
FROM mysql.innodb_index_stats WHERE stat_name = 'size'
"""

_MY_SINCE = """
SELECT DATE_FORMAT(NOW() - INTERVAL CAST(variable_value AS UNSIGNED) SECOND, '%Y-%m-%d')
FROM performance_schema.global_status WHERE variable_name = 'Uptime'
"""


def _days_since(date_text: str | None) -> int | None:
    """Dias desde uma data `AAAA-MM-DD`; None se ela faltar ou não for uma data."""
    if not date_text:
        return None
    try:
        return max((dt.date.today() - dt.date.fromisoformat(date_text[:10])).days, 0)
    except ValueError:
        return None


def _int(value: Any) -> int:
    return int(value) if value is not None else 0


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return "" if value is None else str(value)


def _tables(
    rows: list[tuple[Any, ...]],
    stats: dict[tuple[str, str], tuple[str, int]] | None = None,
) -> list[TableInfo]:
    # colunas: schema, nome, linhas, dados, índices, total, lidas sem índice, lidas por índice,
    # tem PK, nº de índices, DATA_FREE (MySQL), engine (MySQL)
    return [
        {
            "schema": _text(r[0]),
            "name": _text(r[1]),
            "estimated_rows": _int(r[2]),
            "data_bytes": _int(r[3]),
            "index_bytes": _int(r[4]),
            "total_bytes": _int(r[5]),
            "full_scan_rows": _int(r[6]),
            "index_rows": _int(r[7]),
            "has_primary_key": bool(r[8]),
            "index_count": _int(r[9]),
            **_maintenance(r, stats),
            **_table_usage(r),
        }
        for r in rows
    ]


class _TableUsage(TypedDict):
    last_used_at: str | None
    last_used_days: int | None
    inserts: int | None
    updates: int | None
    deletes: int | None
    usage_status: str
    usage_window_days: int | None


_USAGE_COLUMN = 12


def _opt_int(value: Any) -> int | None:
    return None if value is None else int(value)


def _table_usage(r: tuple[Any, ...]) -> _TableUsage:
    # colunas a partir da 12ª (PostgreSQL): último uso, dias, inserções, atualizações, exclusões
    if len(r) <= _USAGE_COLUMN:
        return {
            "last_used_at": None,
            "last_used_days": None,
            "inserts": None,
            "updates": None,
            "deletes": None,
            "usage_status": "unknown",
            "usage_window_days": None,
        }
    return {
        "last_used_at": None if r[12] is None else _text(r[12]),
        "last_used_days": _opt_int(r[13]),
        "inserts": _opt_int(r[14]),
        "updates": _opt_int(r[15]),
        "deletes": _opt_int(r[16]),
        "usage_status": "unknown",
        "usage_window_days": None,
    }


class _Maintenance(TypedDict):
    free_bytes: int | None
    free_pct: float | None
    stats_updated_at: str | None
    stats_age_days: int | None


_DATA_FREE_COLUMN = 10


def _maintenance(
    r: tuple[Any, ...], stats: dict[tuple[str, str], tuple[str, int]] | None
) -> _Maintenance:
    free = r[_DATA_FREE_COLUMN] if len(r) > _DATA_FREE_COLUMN else None
    if free is None:
        free_bytes, free_pct = None, None
    else:
        free_bytes = _int(free)
        total = _int(r[5]) + free_bytes
        free_pct = round(100 * free_bytes / total, 1) if total else 0.0
    found = (stats or {}).get((_text(r[0]), _text(r[1])))
    return {
        "free_bytes": free_bytes,
        "free_pct": free_pct,
        "stats_updated_at": found[0] if found else None,
        "stats_age_days": found[1] if found else None,
    }


def _index(
    r: tuple[Any, ...],
    size: int | None,
    rows_read: Any,
    *,
    backs_constraint: bool,
    definition: str,
) -> IndexInfo:
    return {
        "schema": _text(r[0]),
        "table": _text(r[1]),
        "name": _text(r[2]),
        "columns": _text(r[3]),
        "is_primary": bool(r[4]),
        "is_unique": bool(r[5]),
        "bytes": size,
        "rows_read": _int(rows_read),
        "backs_constraint": backs_constraint,
        "definition": definition,
        "last_used_at": None,
        "last_used_days": None,
        "usage_status": "unknown",
        "usage_window_days": None,
    }


def _pg_indexes(rows: list[tuple[Any, ...]]) -> list[IndexInfo]:
    # colunas: schema, tabela, índice, colunas, primária, única, tamanho, linhas lidas,
    # sustenta constraint, CREATE INDEX, último uso (data), último uso (dias)
    result = []
    for r in rows:
        item = _index(r, _int(r[6]), r[7], backs_constraint=bool(r[8]), definition=_text(r[9]))
        used_at, used_days = (*r[10:12], None, None)[:2]
        item["last_used_at"] = None if used_at is None else _text(used_at)
        item["last_used_days"] = _opt_int(used_days)
        result.append(item)
    return result


def _my_ident(name: str) -> str:
    return "`" + name.replace("`", "``") + "`"


def mysql_index_definitions(rows: list[tuple[Any, ...]]) -> dict[tuple[str, str, str], str]:
    """Comando que recria cada índice, montado de `information_schema.statistics`.

    Colunas: schema, tabela, índice, coluna, expressão, prefixo, ordem (A/D), não única, tipo,
    visível; uma linha por coluna do índice, na ordem.
    """
    parts: dict[tuple[str, str, str], list[str]] = {}
    meta: dict[tuple[str, str, str], tuple[bool, str, bool]] = {}
    for r in rows:
        key = (_text(r[0]), _text(r[1]), _text(r[2]))
        column = _text(r[3])
        item = f"({_text(r[4])})" if not column else _my_ident(column)
        if column and r[5] is not None:
            item += f"({_int(r[5])})"
        if _text(r[6]) == "D":
            item += " DESC"
        parts.setdefault(key, []).append(item)
        meta[key] = (_int(r[7]) == 0, _text(r[8]).upper(), _text(r[9]).upper() == "NO")
    result: dict[tuple[str, str, str], str] = {}
    for key, items in parts.items():
        schema, table, index = key
        unique, kind, invisible = meta[key]
        target = f"{_my_ident(schema)}.{_my_ident(table)}"
        columns = ", ".join(items)
        if index == "PRIMARY":
            result[key] = f"ALTER TABLE {target} ADD PRIMARY KEY ({columns});"
            continue
        prefix = "UNIQUE " if unique else f"{kind} " if kind in ("FULLTEXT", "SPATIAL") else ""
        suffix = " INVISIBLE" if invisible else ""
        result[key] = f"CREATE {prefix}INDEX {_my_ident(index)} ON {target} ({columns}){suffix};"
    return result


def _mysql_indexes(
    rows: list[tuple[Any, ...]],
    sizes: dict[tuple[str, str, str], int] | None,
    definitions: dict[tuple[str, str, str], str] | None = None,
) -> list[IndexInfo]:
    # colunas: schema, tabela, índice, colunas, primária, única, linhas lidas
    result = []
    for r in rows:
        key = (_text(r[0]), _text(r[1]), _text(r[2]))
        result.append(
            _index(
                r,
                None if sizes is None else sizes.get(key),
                r[6],
                # no MySQL, PRIMARY e UNIQUE são as constraints que o índice sustenta
                backs_constraint=bool(r[4]) or bool(r[5]),
                definition=(definitions or {}).get(key, ""),
            )
        )
    if sizes is not None:
        result.sort(key=lambda i: (-(i["bytes"] or 0), i["schema"], i["table"], i["name"]))
    return result


def _first(session: Session, sql: str) -> str | None:
    rows = session.fetch_all(sql)
    return _text(rows[0][0]) if rows and rows[0][0] is not None else None


def _mysql_index_sizes(session: Session) -> dict[tuple[str, str, str], int] | None:
    """Tamanho de cada índice; None sem permissão em `mysql.innodb_index_stats`."""
    try:
        rows = session.fetch_all(_MY_INDEX_SIZES)
    except DbAccessError as exc:
        if exc.kind != ErrorKind.PERMISSION_DENIED:
            raise
        log.info("sem permissão para ler mysql.innodb_index_stats: %s", exc.detail)
        return None
    return {(_text(r[0]), _text(r[1]), _text(r[2])): _int(r[3]) for r in rows}


def _mysql_table_stats(session: Session) -> dict[tuple[str, str], tuple[str, int]] | None:
    """Data e idade das estatísticas de cada tabela; None sem permissão em `mysql`."""
    try:
        rows = session.fetch_all(_MY_TABLE_STATS)
    except DbAccessError as exc:
        if exc.kind != ErrorKind.PERMISSION_DENIED:
            raise
        log.info("sem permissão para ler mysql.innodb_table_stats: %s", exc.detail)
        return None
    return {
        (_text(r[0]), _text(r[1])): (_text(r[2]), max(_int(r[3]), 0))
        for r in rows
        if r[2] is not None
    }


# Sem SELECT em performance_schema (usuário da categoria Leitura): os contadores de leitura
# por índice viram zero em vez de a aba inteira falhar
_MY_NO_IO = (
    "(SELECT CAST(NULL AS CHAR(64)) AS object_schema, CAST(NULL AS CHAR(64)) AS object_name, "
    "CAST(NULL AS CHAR(64)) AS index_name, 0 AS count_read FROM DUAL WHERE FALSE)"
)
_MY_IO_TABLE = "performance_schema.table_io_waits_summary_by_index_usage"


def _mysql_fetch_io(session: Session, sql: str) -> tuple[list[tuple[Any, ...]], bool]:
    """Roda `sql`; sem permissão no performance_schema, de novo sem os contadores (False)."""
    try:
        return session.fetch_all(sql), True
    except DbAccessError as exc:
        if exc.kind != ErrorKind.PERMISSION_DENIED:
            raise
        log.info("sem permissão para ler os contadores de I/O: %s", exc.detail)
        return session.fetch_all(sql.replace(_MY_IO_TABLE, _MY_NO_IO)), False


def _mysql_since(session: Session) -> str | None:
    try:
        return _first(session, _MY_SINCE)
    except DbAccessError as exc:
        if exc.kind != ErrorKind.PERMISSION_DENIED:
            raise
        return None


def read_inventory(session: Session) -> Inventory:
    """Lê tabelas e índices do banco da sessão. Levanta `DbAccessError` se uma consulta falhar."""
    if not session.read_only:
        raise NotReadOnlyError("O inventário só roda em sessão somente leitura.")
    engine = session.server_version.engine
    if engine == "postgresql":
        supported = session.server_version.major >= PG_LAST_USE_MAJOR
        tables = _tables(session.fetch_all(_pg_tables_sql(supported)))
        indexes = _pg_indexes(session.fetch_all(_pg_indexes_sql(supported)))
        since = _first(session, _PG_SINCE)
        sizes_available = True
        stats_available = True
    else:
        table_stats = _mysql_table_stats(session)
        stats_available = table_stats is not None
        table_rows, _ = _mysql_fetch_io(session, _MY_TABLES)
        tables = _tables(table_rows, table_stats)
        sizes = _mysql_index_sizes(session)
        definitions = mysql_index_definitions(session.fetch_all(_MY_INDEX_COLUMNS))
        index_rows, _ = _mysql_fetch_io(session, _MY_INDEXES)
        indexes = _mysql_indexes(index_rows, sizes, definitions)
        since = _mysql_since(session)
        supported = False
        sizes_available = sizes is not None
    truncated = len(tables) > MAX_TABLES or len(indexes) > MAX_INDEXES
    return {
        "engine": engine,
        "stats_since": since,
        "tables": tables[:MAX_TABLES],
        "indexes": indexes[:MAX_INDEXES],
        "index_sizes_available": sizes_available,
        "table_stats_available": stats_available,
        "stats_since_days": _days_since(since),
        "usage_supported": supported,
        "usage_note": None,
        "usage_history_days": None,
        "truncated": truncated,
    }


def apply_usage(inventory: Inventory, limits: Mapping[str, float]) -> Inventory:
    """Preenche `usage_status` de cada tabela e índice com os limites do usuário."""
    active = limits.get("active_days", DEFAULT_ACTIVE_DAYS)
    inactivity = limits.get("inactivity_days", DEFAULT_INACTIVITY_DAYS)
    since_days = inventory["stats_since_days"]
    for item in (*inventory["tables"], *inventory["indexes"]):
        if not inventory["usage_supported"]:
            item["usage_status"] = "unknown"
            continue
        item["usage_status"] = classify_usage(
            item["last_used_days"], since_days, active_days=active, inactivity_days=inactivity
        )
    return inventory
