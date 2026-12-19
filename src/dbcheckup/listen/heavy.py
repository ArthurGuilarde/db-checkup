"""Consultas pesadas que tocam o conjunto de tabelas.

Reusa o módulo das consultas pesadas: lê o ranking uma vez por tabela do conjunto e junta
os resultados, sem repetir a mesma consulta normalizada. Os números são acumulados desde o reset
das estatísticas do servidor, não só do período da escuta.
"""

from __future__ import annotations

from typing import Any

from dbcheckup.dbaccess import Session
from dbcheckup.queries import DEFAULT_LIMIT, HeavyQueriesResult, read_heavy_queries

_SORT_FIELD = {
    "total_time": "total_ms",
    "mean_time": "mean_ms",
    "calls": "calls",
    "rows_read": "rows_read",
}


def _sort_value(query: dict[str, Any], sort: str) -> float:
    return float(query[_SORT_FIELD[sort]])


def heavy_for_tables(
    session: Session,
    tables: list[str],
    *,
    sort: str = "total_time",
    limit: int = DEFAULT_LIMIT,
) -> HeavyQueriesResult:
    """As top `limit` consultas que citam alguma das `tables`."""
    results = [read_heavy_queries(session, sort=sort, limit=limit, table=t) for t in tables]
    if not results:
        raise ValueError("o conjunto precisa de ao menos uma tabela")
    head = results[0]
    if not head["available"]:
        return head
    merged: dict[str, Any] = {}
    for result in results:
        for query in result["queries"]:
            merged.setdefault(query["key"], dict(query))
    ordered = sorted(merged.values(), key=lambda q: _sort_value(q, sort), reverse=True)
    top = ordered[:limit]
    for rank, query in enumerate(top, 1):
        query["rank"] = rank
    return {
        **head,
        "table": ", ".join(tables),
        "matched": len(ordered),
        "hidden": sum(r["hidden"] for r in results),
        "queries": top,
    }
