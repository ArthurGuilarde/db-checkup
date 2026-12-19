"""Linha do tempo da escuta: o período em janelas, com acessos, escritas, locks
e esperas por tabela.

O que a tela desenha e o relatório resume vêm daqui, calculado sobre o que a escuta gravou.
Clicar num ponto abre os eventos da janela (`since`/`until` do ponto em `listen.events`).
"""

from __future__ import annotations

import datetime as dt
from typing import TypedDict

from dbcheckup.listen.io import IoDelta
from dbcheckup.listen.store import EventCount, StoredIo

#: janelas possíveis, em segundos; escolhe a menor que mantém o período em até MAX_POINTS pontos
BUCKET_CHOICES = (30, 60, 300, 600, 1800, 3600, 7200, 21600)
MAX_POINTS = 120


class TableCounts(TypedDict):
    #: sessões que citam a tabela no SQL (leituras do tipo `access`)
    access: int
    #: locks de tabela, de linha e de metadata segurados
    locks: int
    #: esperas por lock (de tabela, linha ou metadata)
    waits: int
    #: linhas lidas e escritas segundo os contadores do servidor
    reads: int
    writes: int


class TimelinePoint(TypedDict):
    start: str
    end: str
    #: soma de todas as tabelas do ponto
    total: TableCounts
    tables: dict[str, TableCounts]


class TimelineResult(TypedDict):
    since: str
    until: str
    bucket_seconds: int
    tables: list[str]
    points: list[TimelinePoint]
    #: soma do período, por tabela
    totals: dict[str, TableCounts]


def bucket_seconds_for(since: dt.datetime, until: dt.datetime) -> int:
    span = max(1.0, (until - since).total_seconds())
    for choice in BUCKET_CHOICES:
        if span / choice <= MAX_POINTS:
            return choice
    return BUCKET_CHOICES[-1]


def _empty() -> TableCounts:
    return {"access": 0, "locks": 0, "waits": 0, "reads": 0, "writes": 0}


def _add(into: TableCounts, other: TableCounts) -> None:
    for key in ("access", "locks", "waits", "reads", "writes"):
        into[key] += other[key]


def _iso(moment: dt.datetime) -> str:
    return moment.astimezone(dt.UTC).isoformat(timespec="seconds")


def build_timeline(  # noqa: PLR0913, PLR0917
    tables: list[str],
    since: dt.datetime,
    until: dt.datetime,
    bucket_seconds: int,
    counts: list[EventCount],
    io_rows: list[StoredIo] | list[IoDelta],
) -> TimelineResult:
    """Junta as contagens de eventos e as diferenças de I/O em janelas de `bucket_seconds`.

    Todas as janelas do período aparecem, mesmo vazias, para o gráfico mostrar os silêncios.
    """
    start_epoch = int(since.timestamp())
    count = max(1, -(-int((until - since).total_seconds()) // bucket_seconds))
    cells: list[dict[str, TableCounts]] = [{} for _ in range(count)]

    def cell(index: int, table: str) -> TableCounts:
        index = max(0, min(index, count - 1))
        return cells[index].setdefault(table, _empty())

    for item in counts:
        entry = cell(item["bucket"], item["table"])
        if item["kind"] == "access":
            entry["access"] += item["count"]
        elif item["kind"] in ("lock", "mdl"):
            entry["locks"] += item["count"]
        elif item["kind"] in ("wait", "mdl_wait"):
            entry["waits"] += item["count"]
    for row in io_rows:
        stamp = dt.datetime.fromisoformat(row["sampled_at"])  # type: ignore[typeddict-item]
        entry = cell((int(stamp.timestamp()) - start_epoch) // bucket_seconds, row["table"])
        entry["reads"] += row["reads"]
        entry["writes"] += row["writes"]

    points: list[TimelinePoint] = []
    totals: dict[str, TableCounts] = {t: _empty() for t in tables}
    for index, per_table in enumerate(cells):
        total = _empty()
        for name, values in per_table.items():
            _add(total, values)
            _add(totals.setdefault(name, _empty()), values)
        begin = since + dt.timedelta(seconds=index * bucket_seconds)
        finish = min(until, begin + dt.timedelta(seconds=bucket_seconds))
        points.append(
            {"start": _iso(begin), "end": _iso(finish), "total": total, "tables": per_table}
        )
    return {
        "since": _iso(since),
        "until": _iso(until),
        "bucket_seconds": bucket_seconds,
        "tables": tables,
        "points": points,
        "totals": totals,
    }
