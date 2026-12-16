"""Gravação, limpeza e leitura das amostras de clientes no banco local."""

from __future__ import annotations

import datetime as dt
import re
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import NamedTuple, TypedDict

from dbcheckup.clients import ClientSession
from dbcheckup.settings import SettingsStore
from dbcheckup.storage import Database

DEFAULT_INTERVAL_SECONDS = 30
DEFAULT_RETENTION_DAYS = 7
INTERVAL_RANGE = (5, 3600)
RETENTION_RANGE = (1, 90)
# a consulta guardada é cortada: o histórico serve para ver o que rodava, não para guardar SQL longo
MAX_QUERY_CHARS = 500
# a linha do tempo junta as amostras em no máximo tantos pontos
MAX_BUCKETS = 240
MAX_HISTORY_ROWS = 50_000

STATE_ORDER = ("idle_in_transaction", "active", "other", "idle")


class ClientKey(NamedTuple):
    """Quem é "um cliente" no histórico: usuário + programa + origem (sem porta)."""

    user: str
    application: str
    host: str


class SamplingSettings(TypedDict):
    interval_seconds: int
    retention_days: int


class HistoryBucket(TypedDict):
    start: str
    end: str
    samples: int
    sessions: int
    active: int
    idle: int
    idle_in_transaction: int
    other: int
    # pior estado visto no ponto (parada com transação > ativa > outro > parada)
    state: str
    max_seconds: int | None
    max_xact_seconds: int | None
    query: str
    pids: list[int]


class ClientHistory(TypedDict):
    connection_id: int
    user: str
    application: str
    client_host: str
    since: str
    until: str
    bucket_seconds: int
    buckets: list[HistoryBucket]
    truncated: bool


def _clamp(value: object, low: int, high: int, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return default
    return max(low, min(high, int(value)))


def get_settings(store: SettingsStore) -> SamplingSettings:
    return {
        "interval_seconds": _clamp(
            store.get("sampling.interval_seconds"), *INTERVAL_RANGE, DEFAULT_INTERVAL_SECONDS
        ),
        "retention_days": _clamp(
            store.get("sampling.retention_days"), *RETENTION_RANGE, DEFAULT_RETENTION_DAYS
        ),
    }


def set_settings(
    store: SettingsStore, *, interval_seconds: int | None = None, retention_days: int | None = None
) -> SamplingSettings:
    """Grava o que vier; fora da faixa levanta `ValueError`."""
    for name, value, (low, high) in (
        ("interval_seconds", interval_seconds, INTERVAL_RANGE),
        ("retention_days", retention_days, RETENTION_RANGE),
    ):
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise ValueError(f"{name} precisa ser inteiro entre {low} e {high}")
        store.set(f"sampling.{name}", value)
    return get_settings(store)


_PORT = re.compile(r":\d+$")


def client_host(client: str) -> str:
    """Origem sem a porta (o MySQL devolve `host:porta`; a porta muda a cada conexão)."""
    if client.startswith("[") or client.count(":") > 1:  # IPv6
        return client
    return _PORT.sub("", client)


def _iso(moment: dt.datetime) -> str:
    return moment.astimezone(dt.UTC).isoformat(timespec="seconds")


def _parse(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text)


@dataclass
class _Bucket:
    """Amostras de um ponto da linha do tempo."""

    per_sample: dict[str, dict[str, int]] = field(default_factory=dict)
    pids: set[int] = field(default_factory=set)
    max_seconds: int | None = None
    max_xact: int | None = None
    query: str = ""

    def add(self, row: sqlite3.Row) -> None:
        counts = self.per_sample.setdefault(row["sampled_at"], dict.fromkeys(STATE_ORDER, 0))
        state = row["state"] if row["state"] in counts else "other"
        counts[state] += 1
        self.pids.add(int(row["pid"]))
        seconds, xact, query = row["seconds"], row["xact_seconds"], row["query"]
        if seconds is not None and (self.max_seconds is None or seconds > self.max_seconds):
            self.max_seconds = int(seconds)
            if query:
                self.query = query
        elif not self.query and query:
            self.query = query
        if xact is not None and (self.max_xact is None or xact > self.max_xact):
            self.max_xact = int(xact)

    def finish(self, start: dt.datetime, seconds: int, until: dt.datetime) -> HistoryBucket:
        samples = list(self.per_sample.values())
        # contagem do ponto = o maior número visto numa amostra dele, por estado
        peak = {s: max(c[s] for c in samples) for s in STATE_ORDER}
        worst = next((s for s in STATE_ORDER if peak[s]), "idle")
        return {
            "start": _iso(start),
            "end": _iso(min(until, start + dt.timedelta(seconds=seconds))),
            "samples": len(samples),
            "sessions": max(sum(c.values()) for c in samples),
            "active": peak["active"],
            "idle": peak["idle"],
            "idle_in_transaction": peak["idle_in_transaction"],
            "other": peak["other"],
            "state": worst,
            "max_seconds": self.max_seconds,
            "max_xact_seconds": self.max_xact,
            "query": self.query,
            "pids": sorted(self.pids),
        }


class SampleStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def record(
        self, connection_id: int, sampled_at: dt.datetime, sessions: Iterable[ClientSession]
    ) -> int:
        at = _iso(sampled_at)
        rows = []
        for s in sessions:
            seconds = s["query_seconds"] if s["state"] == "active" else s["state_seconds"]
            # a consulta de uma sessão parada é antiga e se repete a cada amostra: não guarda
            query = "" if s["state"] == "idle" else s["query"][:MAX_QUERY_CHARS]
            rows.append(
                (
                    connection_id,
                    at,
                    s["pid"],
                    s["user"],
                    s["application"],
                    client_host(s["client"]),
                    s["database"],
                    s["state"],
                    seconds,
                    s["xact_seconds"],
                    query,
                )
            )
        with self.db.transaction() as conn:
            conn.executemany(
                "INSERT INTO client_samples (connection_id, sampled_at, pid, user_name, "
                "application, client_host, database_name, state, seconds, xact_seconds, query) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        return len(rows)

    def purge(self, now: dt.datetime, retention_days: int) -> int:
        """Apaga as amostras mais velhas que o tempo de guarda. Devolve quantas apagou."""
        limit = _iso(now - dt.timedelta(days=retention_days))
        with self.db.transaction() as conn:
            return conn.execute(
                "DELETE FROM client_samples WHERE sampled_at < ?", (limit,)
            ).rowcount

    def count(self, connection_id: int | None = None) -> int:
        if connection_id is None:
            return int(self.db.query("SELECT count(*) FROM client_samples")[0][0])
        return int(
            self.db.query(
                "SELECT count(*) FROM client_samples WHERE connection_id = ?", (connection_id,)
            )[0][0]
        )

    def history(
        self,
        connection_id: int,
        key: ClientKey,
        *,
        since: dt.datetime,
        until: dt.datetime,
    ) -> ClientHistory:
        """Linha do tempo de um cliente (usuário + programa + origem) entre `since` e `until`."""
        rows = self.db.query(
            "SELECT sampled_at, pid, state, seconds, xact_seconds, query FROM client_samples "
            "WHERE connection_id = ? AND user_name = ? AND application = ? AND client_host = ? "
            "AND sampled_at >= ? AND sampled_at <= ? ORDER BY sampled_at, pid LIMIT ?",
            (
                connection_id,
                key.user,
                key.application,
                key.host,
                _iso(since),
                _iso(until),
                MAX_HISTORY_ROWS + 1,
            ),
        )
        truncated = len(rows) > MAX_HISTORY_ROWS
        rows = rows[:MAX_HISTORY_ROWS]
        span = max(1, int((until - since).total_seconds()))
        bucket_seconds = max(1, -(-span // MAX_BUCKETS))
        buckets: dict[int, _Bucket] = {}
        for row in rows:
            at = _parse(row["sampled_at"])
            index = int((at - since).total_seconds()) // bucket_seconds
            buckets.setdefault(index, _Bucket()).add(row)
        result = [
            buckets[i].finish(
                since + dt.timedelta(seconds=i * bucket_seconds), bucket_seconds, until
            )
            for i in sorted(buckets)
        ]
        return {
            "connection_id": connection_id,
            "user": key.user,
            "application": key.application,
            "client_host": key.host,
            "since": _iso(since),
            "until": _iso(until),
            "bucket_seconds": bucket_seconds,
            "buckets": result,
            "truncated": truncated,
        }
