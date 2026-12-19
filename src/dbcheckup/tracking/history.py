"""Linha de base: as execuções que o histórico de sessões ainda guarda de uma versão.

Amostras seguidas da mesma sessão com a mesma consulta viram uma execução, com a maior duração e
as maiores linhas e tabelas travadas vistas. É o que a amostragem já gravou.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence

from dbcheckup.storage import Database
from dbcheckup.tracking.store import NewExecution, Version
from dbcheckup.tracking.textnorm import normalize, same_statement

#: o histórico corta a consulta neste tamanho (`sampling.store.MAX_QUERY_CHARS`)
SAMPLE_QUERY_CHARS = 500
#: o texto do servidor vem cortado a partir deste tamanho (`max_digest_length`)
DIGEST_TRUNCATED = 1024
_CHUNK = 400


def _parse(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text)


def _larger(a: int | None, b: object) -> int | None:
    if b is None:
        return a
    value = int(str(b))
    return value if a is None or value > a else a


def executions_from_samples(
    db: Database, connection_id: int, version: Version, *, gap_seconds: int
) -> list[NewExecution]:
    """As execuções da versão que as amostras de sessões mostram, da mais antiga à mais nova."""
    target = normalize(version["sql"])
    truncated = len(version["sql"]) >= DIGEST_TRUNCATED
    distinct = db.query(
        "SELECT DISTINCT query FROM client_samples "
        "WHERE connection_id = ? AND state = 'active' AND query <> ''",
        (connection_id,),
    )
    texts = [
        r["query"]
        for r in distinct
        if same_statement(
            normalize(r["query"]),
            target,
            a_truncated=len(r["query"]) >= SAMPLE_QUERY_CHARS,
            b_truncated=truncated,
        )
    ]
    if not texts:
        return []
    rows = []
    for start in range(0, len(texts), _CHUNK):
        chunk: Sequence[str] = texts[start : start + _CHUNK]
        marks = ", ".join("?" for _ in chunk)
        rows += db.query(
            "SELECT sampled_at, pid, seconds, rows_locked, tables_locked FROM client_samples "
            f"WHERE connection_id = ? AND state = 'active' AND query IN ({marks})",
            (connection_id, *chunk),
        )
    rows.sort(key=lambda r: (int(r["pid"]), r["sampled_at"]))
    runs: list[list[tuple[int, dt.datetime, int | None, int | None, int | None]]] = []
    for r in rows:
        at = _parse(r["sampled_at"])
        seconds = None if r["seconds"] is None else int(r["seconds"])
        point = (int(r["pid"]), at, seconds, r["rows_locked"], r["tables_locked"])
        if runs:
            last = runs[-1][-1]
            same = (
                last[0] == point[0]
                and (at - last[1]).total_seconds() <= gap_seconds
                and not (seconds is not None and last[2] is not None and seconds < last[2])
            )
            if same:
                runs[-1].append(point)
                continue
        runs.append([point])
    out: list[NewExecution] = []
    for run in runs:
        first, last = run[0], run[-1]
        longest = max((p[2] for p in run if p[2] is not None), default=0)
        locked: int | None = None
        tables: int | None = None
        for p in run:
            locked, tables = _larger(locked, p[3]), _larger(tables, p[4])
        started = first[1] - dt.timedelta(seconds=first[2] or 0)
        out.append(
            {
                "version_id": version["id"],
                "started_at": started,
                "ended_at": last[1],
                "duration_ms": longest * 1000.0,
                "rows_locked": locked,
                "tables_locked": tables,
                "session_pid": first[0],
                "origin": "history",
                "batch_count": 1,
                "source_key": f"h:{first[0]}:{started.isoformat(timespec='seconds')}",
            }
        )
    out.sort(key=lambda e: e["ended_at"])
    return out
