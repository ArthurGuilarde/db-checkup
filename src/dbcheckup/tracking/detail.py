"""Detalhe de um acompanhamento: números de cada versão, comparação e execuções do período.
Só monta o que está no banco local."""

from __future__ import annotations

import csv
import datetime as dt
import io
from typing import Any, TypedDict, cast

from dbcheckup.tracking.store import (
    Execution,
    Suggestion,
    Tracking,
    TrackingStore,
    Version,
)

PERIOD_HOURS = (24, 168, 720)
#: com menos execuções que isto a comparação vem com aviso
MIN_SAMPLE = 3


class VersionStats(TypedDict):
    #: quantas execuções (o lote conta as que soma)
    executions: int
    #: recorded = coletadas pelo app | imported = resumo da aba Consultas | none
    source: str
    mean_ms: float | None
    max_ms: float | None
    #: linhas lidas por execução (PostgreSQL: blocos, aproximado)
    rows_read_avg: int | None
    #: pior número visto de linhas e de tabelas travadas
    rows_locked_max: int | None
    tables_locked_max: int | None
    #: quantas execuções vieram de lote (só a média delas é conhecida)
    batched: int


class VersionDetail(Version):
    stats: VersionStats


class Comparison(TypedDict):
    available: bool
    previous_number: int | None
    current_number: int | None
    #: quantas vezes a atual é mais rápida (>1) ou mais lenta (<1) que a anterior, pela média
    ratio: float | None
    #: faster | slower | same
    direction: str | None
    #: variação em % (negativa = diminuiu) de duração, linhas lidas e linhas e tabelas travadas
    duration_pct: float | None
    rows_read_pct: float | None
    rows_locked_pct: float | None
    tables_locked_pct: float | None
    #: a versão atual tem menos de 3 execuções
    low_sample: bool


class TrackingDetail(TypedDict):
    tracking: Tracking
    versions: list[VersionDetail]
    comparison: Comparison
    suggestions: list[Suggestion]
    hours: int
    since: str
    until: str
    #: execuções do período, da mais recente para a mais antiga
    executions: list[Execution]
    truncated: bool
    rows_read_kind: str


def version_stats(store: TrackingStore, version: Version) -> VersionStats:
    rows = store.all_executions(version["id"])
    if rows:
        total = sum(int(r["batch_count"]) for r in rows)
        weighted = sum(float(r["duration_ms"]) * int(r["batch_count"]) for r in rows)
        reads = [
            (int(r["rows_read"]), int(r["batch_count"])) for r in rows if r["rows_read"] is not None
        ]
        read_weight = sum(w for _, w in reads)
        locked = [int(r["rows_locked"]) for r in rows if r["rows_locked"] is not None]
        tables = [int(r["tables_locked"]) for r in rows if r["tables_locked"] is not None]
        return {
            "executions": total,
            "source": "recorded",
            "mean_ms": round(weighted / total, 3),
            "max_ms": round(max(float(r["duration_ms"]) for r in rows), 3),
            "rows_read_avg": round(sum(v * w for v, w in reads) / read_weight)
            if read_weight
            else None,
            "rows_locked_max": max(locked) if locked else None,
            "tables_locked_max": max(tables) if tables else None,
            "batched": sum(int(r["batch_count"]) for r in rows if r["origin"] == "batch"),
        }
    if version["base_executions"] > 0:
        return {
            "executions": version["base_executions"],
            "source": "imported",
            "mean_ms": version["base_mean_ms"],
            "max_ms": version["base_max_ms"],
            "rows_read_avg": round(version["base_rows_read"] / version["base_executions"]),
            "rows_locked_max": None,
            "tables_locked_max": None,
            "batched": 0,
        }
    return {
        "executions": 0,
        "source": "none",
        "mean_ms": None,
        "max_ms": None,
        "rows_read_avg": None,
        "rows_locked_max": None,
        "tables_locked_max": None,
        "batched": 0,
    }


def _pct(before: float | int | None, after: float | int | None) -> float | None:
    if before is None or after is None or not before:
        return None
    return round((after - before) / before * 100, 1)


def compare_versions(versions: list[VersionDetail]) -> Comparison:
    """A versão atual contra a anterior: vezes e %."""
    current = next((v for v in versions if v["role"] == "current"), None)
    previous = next((v for v in versions if v["role"] == "previous"), None)
    empty: Comparison = {
        "available": False,
        "previous_number": previous["number"] if previous else None,
        "current_number": current["number"] if current else None,
        "ratio": None,
        "direction": None,
        "duration_pct": None,
        "rows_read_pct": None,
        "rows_locked_pct": None,
        "tables_locked_pct": None,
        "low_sample": current is None or current["stats"]["executions"] < MIN_SAMPLE,
    }
    if current is None or previous is None:
        return empty
    a, b = previous["stats"], current["stats"]
    if not a["mean_ms"] or b["mean_ms"] is None or not b["mean_ms"]:
        return empty
    ratio = round(a["mean_ms"] / b["mean_ms"], 2)
    direction = "faster" if ratio > 1.05 else "slower" if ratio < 0.95 else "same"  # noqa: PLR2004
    return {
        **empty,
        "available": True,
        "ratio": ratio,
        "direction": direction,
        "duration_pct": _pct(a["mean_ms"], b["mean_ms"]),
        "rows_read_pct": _pct(a["rows_read_avg"], b["rows_read_avg"]),
        "rows_locked_pct": _pct(a["rows_locked_max"], b["rows_locked_max"]),
        "tables_locked_pct": _pct(a["tables_locked_max"], b["tables_locked_max"]),
    }


def build_detail(
    store: TrackingStore,
    tracking: Tracking,
    *,
    hours: int,
    engine: str,
    now: dt.datetime | None = None,
) -> TrackingDetail:
    moment = now or dt.datetime.now(dt.UTC)
    since = moment - dt.timedelta(hours=hours)
    versions = [
        cast("VersionDetail", {**v, "stats": version_stats(store, v)})
        for v in store.versions(tracking["id"])
    ]
    executions, truncated = store.executions(tracking["id"], since=since, until=moment)
    return {
        "tracking": tracking,
        "versions": versions,
        "comparison": compare_versions(versions),
        "suggestions": store.suggestions(tracking["id"]),
        "hours": hours,
        "since": since.isoformat(timespec="seconds"),
        "until": moment.isoformat(timespec="seconds"),
        "executions": executions,
        "truncated": truncated,
        "rows_read_kind": "blocks" if engine == "postgresql" else "rows_examined",
    }


CSV_HEADERS = (
    "started_at",
    "ended_at",
    "version",
    "digest",
    "duration_ms",
    "rows_read",
    "rows_sent",
    "rows_affected",
    "rows_locked",
    "tables_locked",
    "session",
    "origin",
    "executions",
)


def executions_csv(executions: list[Execution], versions: list[Version]) -> str:
    """As execuções em CSV (UTF-8), da mais recente para a mais antiga."""
    digests = {v["id"]: v["digest"] or "" for v in versions}
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(CSV_HEADERS)
    for e in executions:
        cells: list[Any] = [
            e["started_at"],
            e["ended_at"],
            e["version_number"],
            digests.get(e["version_id"], ""),
            e["duration_ms"],
            e["rows_read"],
            e["rows_sent"],
            e["rows_affected"],
            e["rows_locked"],
            e["tables_locked"],
            e["session_pid"],
            e["origin"],
            e["batch_count"],
        ]
        writer.writerow(["" if c is None else c for c in cells])
    return out.getvalue()
