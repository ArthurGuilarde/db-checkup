"""Snapshots locais do ranking e comparação entre dois momentos.

Os contadores do servidor são acumulados. Para saber o que pesou numa janela, o app guarda leituras
no SQLite local (só texto normalizado e contagens, nunca valores de parâmetros nem exemplos) e
subtrai uma da outra.
"""

from __future__ import annotations

import datetime as dt
from typing import Any, TypedDict, cast

from dbcheckup.dbaccess import Session
from dbcheckup.queries.hints import hint_for
from dbcheckup.queries.reader import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    SORTS,
    HeavyQueriesResult,
    HeavyQuery,
    _matches,
    _tables,
    in_schema,
    parse_schema_filter,
    parse_table_filter,
    read_heavy_queries,
    schemas_of,
)
from dbcheckup.storage import Database

KEEP_SNAPSHOTS = 30
KEEP_DAYS = 30
#: quantas consultas cada snapshot guarda (as de maior tempo total e as mais executadas)
PER_SNAPSHOT = MAX_LIMIT


class SnapshotInfo(TypedDict):
    id: int
    taken_at: str
    #: início do acumulado no momento da leitura (None quando o servidor não diz)
    stats_since: str | None
    items: int


class CompareResult(TypedDict):
    engine: str
    available: bool
    reason: str | None
    #: início e fim da janela (ISO 8601 UTC)
    period_from: str
    period_to: str
    #: o segundo ponto é a leitura de agora
    to_now: bool
    #: as estatísticas foram zeradas entre os dois pontos: o período está incompleto
    incomplete: bool
    sort: str
    limit: int
    table: str | None
    #: filtro de banco/schema inteiro
    schema: str | None
    #: bancos/schemas que aparecem nas consultas da janela, para o seletor
    schemas: list[str]
    matched: int
    queries: list[HeavyQuery]


def _iso(moment: dt.datetime) -> str:
    return moment.astimezone(dt.UTC).isoformat(timespec="seconds")


def collect(session: Session, include_system: bool = False) -> HeavyQueriesResult:
    """Lê as consultas mais pesadas por tempo total e por execuções e junta numa lista só."""
    first = read_heavy_queries(
        session, sort="total_time", limit=PER_SNAPSHOT, include_system=include_system
    )
    if not first["available"]:
        return first
    second = read_heavy_queries(
        session, sort="calls", limit=PER_SNAPSHOT, include_system=include_system
    )
    merged = {q["key"]: q for q in [*first["queries"], *second["queries"]]}
    first["queries"] = list(merged.values())
    first["matched"] = len(first["queries"])
    return first


class SnapshotStore:
    """Snapshots por conexão no SQLite local."""

    def __init__(self, database: Database, connection_id: int) -> None:
        self._db = database
        self._connection_id = connection_id

    def save(self, result: HeavyQueriesResult, now: dt.datetime | None = None) -> SnapshotInfo:
        now = now or dt.datetime.now(dt.UTC)
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO query_snapshots (connection_id, taken_at, stats_since) "
                "VALUES (?, ?, ?)",
                (self._connection_id, _iso(now), result["since"]),
            )
            snapshot_id = int(cursor.lastrowid or 0)
            conn.executemany(
                "INSERT INTO query_snapshot_items (snapshot_id, key, schema, user_name, sql, "
                "calls, total_ms, rows_read, digest) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        snapshot_id,
                        q["key"],
                        q["schema"],
                        q["user"],
                        q["sql"],
                        q["calls"],
                        q["total_ms"],
                        q["rows_read"],
                        q["digest"],
                    )
                    for q in result["queries"]
                ],
            )
        self.prune(now)
        return {
            "id": snapshot_id,
            "taken_at": _iso(now),
            "stats_since": result["since"],
            "items": len(result["queries"]),
        }

    def prune(self, now: dt.datetime) -> None:
        """Apaga o que passou dos dias de guarda e o que excede o máximo por conexão."""
        limit = _iso(now - dt.timedelta(days=KEEP_DAYS))
        with self._db.transaction() as conn:
            conn.execute(
                "DELETE FROM query_snapshots WHERE connection_id = ? AND taken_at < ?",
                (self._connection_id, limit),
            )
            conn.execute(
                "DELETE FROM query_snapshots WHERE connection_id = ? AND id NOT IN ("
                "SELECT id FROM query_snapshots WHERE connection_id = ? "
                "ORDER BY taken_at DESC, id DESC LIMIT ?)",
                (self._connection_id, self._connection_id, KEEP_SNAPSHOTS),
            )

    def list(self) -> list[SnapshotInfo]:
        """Do mais novo para o mais antigo."""
        rows = self._db.query(
            "SELECT s.id, s.taken_at, s.stats_since, "
            "(SELECT count(*) FROM query_snapshot_items i WHERE i.snapshot_id = s.id) AS n "
            "FROM query_snapshots s WHERE s.connection_id = ? ORDER BY s.taken_at DESC, s.id DESC",
            (self._connection_id,),
        )
        return [
            {
                "id": int(r["id"]),
                "taken_at": r["taken_at"],
                "stats_since": r["stats_since"],
                "items": int(r["n"]),
            }
            for r in rows
        ]

    def delete(self, snapshot_id: int) -> bool:
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM query_snapshots WHERE id = ? AND connection_id = ?",
                (snapshot_id, self._connection_id),
            )
        return cursor.rowcount > 0

    def load(self, snapshot_id: int) -> tuple[SnapshotInfo, dict[str, HeavyQuery]] | None:
        head = next(
            (s for s in self.list() if s["id"] == snapshot_id),
            None,
        )
        if head is None:
            return None
        rows = self._db.query(
            "SELECT key, schema, user_name, sql, calls, total_ms, rows_read, digest "
            "FROM query_snapshot_items WHERE snapshot_id = ?",
            (snapshot_id,),
        )
        items = {
            r["key"]: _item(
                r["key"],
                r["schema"],
                r["user_name"],
                r["sql"],
                int(r["calls"]),
                float(r["total_ms"]),
                int(r["rows_read"]),
                r["digest"],
            )
            for r in rows
        }
        return head, items


def _item(  # noqa: PLR0913, PLR0917
    key: str,
    schema: str,
    user: str | None,
    sql: str,
    calls: int,
    total_ms: float,
    rows_read: int,
    digest: str | None = None,
) -> HeavyQuery:
    return {
        "rank": 0,
        "key": key,
        "schema": schema,
        "user": user,
        "sql": sql,
        "sample_sql": None,
        "calls": calls,
        "total_ms": total_ms,
        "mean_ms": round(total_ms / calls, 3) if calls else 0.0,
        "max_ms": 0.0,
        "rows": 0,
        "rows_read": rows_read,
        "no_index_calls": None,
        "tables": _tables(sql),
        "truncated": False,
        "first_seen": None,
        "last_seen": None,
        "hint": None,
        "digest": digest,
    }


_SORT_FIELD = {
    "total_time": "total_ms",
    "mean_time": "mean_ms",
    "calls": "calls",
    "rows_read": "rows_read",
}


def compare(  # noqa: PLR0913
    engine: str,
    before: tuple[SnapshotInfo, dict[str, HeavyQuery]],
    after: tuple[SnapshotInfo, dict[str, HeavyQuery]],
    *,
    to_now: bool = False,
    sort: str = "total_time",
    limit: int = DEFAULT_LIMIT,
    table: str | None = None,
    schema: str | None = None,
) -> CompareResult:
    """O que mais pesou entre dois pontos: a diferença dos contadores, consulta por consulta.

    Consulta nova entra inteira; a que sumiu do segundo ponto é ignorada. Se as estatísticas foram
    zeradas entre os pontos (o início do acumulado mudou ou algum contador diminuiu), vale o valor
    do segundo ponto e o resultado vem marcado como incompleto."""
    if sort not in SORTS:
        raise ValueError(f"ordenação desconhecida: {sort}")
    head_a, items_a = before
    head_b, items_b = after
    reset = (
        head_a["stats_since"] is not None
        and head_b["stats_since"] is not None
        and head_a["stats_since"] != head_b["stats_since"]
    )
    deltas: list[HeavyQuery] = []
    for key, now_item in items_b.items():
        old = items_a.get(key)
        item = now_item.copy()
        if old is not None:
            if now_item["calls"] < old["calls"] or now_item["total_ms"] < old["total_ms"]:
                reset = True  # contador diminuiu: o valor atual é só o de depois do reset
            else:
                item["calls"] = now_item["calls"] - old["calls"]
                item["total_ms"] = round(now_item["total_ms"] - old["total_ms"], 3)
                item["rows_read"] = now_item["rows_read"] - old["rows_read"]
        if item["calls"] <= 0:
            continue
        item["mean_ms"] = round(item["total_ms"] / item["calls"], 3)
        deltas.append(item)
    schemas = schemas_of(deltas)
    only = parse_schema_filter(schema)
    if only:
        deltas = [q for q in deltas if in_schema(q, only)]
    wanted = parse_table_filter(table)
    if wanted:
        deltas = [q for q in deltas if _matches(q["tables"], wanted)]
    field = _SORT_FIELD[sort]
    deltas.sort(key=lambda q: (-cast("Any", q)[field], -q["calls"], q["key"]))
    top = deltas[: max(1, min(int(limit), MAX_LIMIT))]
    for rank, q in enumerate(top, 1):
        q["rank"] = rank
        q["hint"] = hint_for(engine, q["sql"])
    return {
        "engine": engine,
        "available": True,
        "reason": None,
        "period_from": head_a["taken_at"],
        "period_to": head_b["taken_at"],
        "to_now": to_now,
        "incomplete": reset,
        "sort": sort,
        "limit": max(1, min(int(limit), MAX_LIMIT)),
        "table": table.strip() if table and table.strip() else None,
        "schema": only,
        "schemas": schemas,
        "matched": len(deltas),
        "queries": top,
    }


def live_point(
    result: HeavyQueriesResult, now: dt.datetime | None = None
) -> tuple[SnapshotInfo, dict[str, HeavyQuery]]:
    """A leitura de agora como um ponto de comparação (sem guardar)."""
    when = _iso(now or dt.datetime.now(dt.UTC))
    info: SnapshotInfo = {
        "id": 0,
        "taken_at": when,
        "stats_since": result["since"],
        "items": len(result["queries"]),
    }
    return info, {q["key"]: q for q in result["queries"]}
