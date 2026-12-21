"""Consultas mais pesadas: top N, geral, de um banco/schema ou de uma tabela.

    from dbcheckup.queries import read_heavy_queries
    result = read_heavy_queries(session, sort="total_time", limit=20, table="shop.orders")

Só lê, em sessão somente leitura (ADR-008). Os números são acumulados desde o último reset das
estatísticas do servidor, não um histórico por horário.
"""

from __future__ import annotations

from dbcheckup.queries.fulltext import FullTextStore
from dbcheckup.queries.reader import (
    DEFAULT_LIMIT,
    MAX_CANDIDATES,
    MAX_LIMIT,
    SORTS,
    HeavyQueriesResult,
    HeavyQuery,
    in_schema,
    parse_schema_filter,
    parse_table_filter,
    read_heavy_queries,
)
from dbcheckup.queries.snapshots import (
    CompareResult,
    SnapshotInfo,
    SnapshotStore,
    collect,
    compare,
    live_point,
)

__all__ = [
    "DEFAULT_LIMIT",
    "MAX_CANDIDATES",
    "MAX_LIMIT",
    "SORTS",
    "CompareResult",
    "FullTextStore",
    "HeavyQueriesResult",
    "HeavyQuery",
    "SnapshotInfo",
    "SnapshotStore",
    "collect",
    "compare",
    "in_schema",
    "live_point",
    "parse_schema_filter",
    "parse_table_filter",
    "read_heavy_queries",
]
