"""Gravação, limpeza e leitura das amostras de clientes no banco local."""

from __future__ import annotations

import datetime as dt
import itertools
import re
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple, TypedDict

from dbcheckup.clients import ClientSession
from dbcheckup.settings import SettingsStore
from dbcheckup.storage import Database

DEFAULT_INTERVAL_SECONDS = 30
DEFAULT_RETENTION_DAYS = 7
DEFAULT_MAX_ROWS = 500_000
INTERVAL_RANGE = (5, 3600)
RETENTION_RANGE = (1, 90)
MAX_ROWS_RANGE = (10_000, 5_000_000)
# amostras mais velhas que isto são compactadas: uma por sessão, estado e janela de 10 minutos
COMPACT_AFTER_HOURS = 24
# depois de apagar tantas linhas de uma vez, o arquivo local é compactado (VACUUM)
VACUUM_AFTER_ROWS = 20_000
# ao passar do limite de linhas, apaga as mais velhas até sobrar esta fração do limite
LIMIT_TRIM_TO = 0.9
# bytes por linha além dos textos (índices e cabeçalhos do SQLite), para a estimativa de tamanho
ROW_OVERHEAD_BYTES = 80
# a consulta guardada é cortada: o histórico serve para ver o que rodava, não para guardar SQL longo
MAX_QUERY_CHARS = 500
# a linha do tempo junta as amostras em no máximo tantos pontos
MAX_BUCKETS = 240
#: Tamanhos de ponto que dá para ler ("cada ponto resume 15 min"), em segundos.
BUCKET_STEPS = (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200)


def bucket_size(span_seconds: int) -> int:
    """Menor tamanho redondo de ponto que mantém o período em até MAX_BUCKETS pontos."""
    need = max(1, -(-span_seconds // MAX_BUCKETS))
    return next((step for step in BUCKET_STEPS if step >= need), need)


MAX_HISTORY_ROWS = 50_000

# do pior para o menos grave: uma sessão desfazendo uma transação vem antes de todas
# na compactação fica, por janela, a leitura que mais mexeu em linhas, depois tabelas, depois a mais
# longa; limitado para a soma caber num inteiro de 64 bits
_KEEP_RANK = (
    "min(max(coalesce(rows_locked, 0), coalesce(rows_modified, 0)), 90000000) * 100000000000 + "
    "min(coalesce(tables_locked, 0), 999) * 100000000 + min(coalesce(seconds, -1) + 1, 99999999)"
)

STATE_ORDER = ("rolling_back", "idle_in_transaction", "active", "other", "idle")


class ClientKey(NamedTuple):
    """Quem é "um cliente" no histórico: usuário + programa + origem (sem porta).

    `application` e `host` em None valem "qualquer um": o histórico do usuário inteiro.
    """

    user: str
    application: str | None
    host: str | None


def _key_filter(key: ClientKey) -> tuple[str, list[object]]:
    """Condição SQL e argumentos de um cliente; programa e origem em None não filtram."""
    sql = "user_name = ?"
    args: list[object] = [key.user]
    if key.application is not None:
        sql += " AND application = ?"
        args.append(key.application)
    if key.host is not None:
        sql += " AND client_host = ?"
        args.append(key.host)
    return sql, args


class SeenClient(TypedDict):
    """Cliente que aparece no histórico gravado: abre o histórico sem sessão viva."""

    user: str
    application: str
    client_host: str
    first_seen: str
    last_seen: str
    samples: int


class SamplingSettings(TypedDict):
    interval_seconds: int
    retention_days: int
    max_rows: int


class ConnectionHistoryStats(TypedDict):
    connection_id: int
    rows: int
    estimated_bytes: int
    oldest: str | None
    newest: str | None


class HistoryStats(TypedDict):
    rows: int
    estimated_bytes: int
    #: tamanho do arquivo do banco local inteiro e o que o VACUUM devolveria
    db_bytes: int
    reclaimable_bytes: int
    max_rows: int
    connections: list[ConnectionHistoryStats]


class MaintenanceResult(TypedDict):
    expired: int
    compacted: int
    trimmed: int
    vacuumed: bool


class HistoryBucket(TypedDict):
    start: str
    end: str
    samples: int
    sessions: int
    active: int
    idle: int
    idle_in_transaction: int
    other: int
    # sessões desfazendo uma transação (rollback) e quanto durou o maior rollback visto no ponto,
    # medido pelas leituras: do primeiro ao último ponto seguido mais um intervalo
    rolling_back: int
    rollback_seconds: int | None
    # o que a transação aberta mais travou no ponto, e a sessão de onde vem. None quando
    # nenhuma sessão tinha transação ou o banco não informa (PostgreSQL só conta tabelas)
    max_rows_modified: int | None
    max_rows_locked: int | None
    max_tables_locked: int | None
    locked_pid: int | None
    # pior estado visto no ponto (rollback > parada com transação > ativa > outro > parada)
    state: str
    max_seconds: int | None
    max_xact_seconds: int | None
    query: str
    pids: list[int]
    # sessão (pid) de onde vêm o pior estado e a consulta mostrados no ponto
    worst_pid: int | None
    query_pid: int | None
    # estado da sessão da consulta: parada = a consulta já terminou
    query_state: str
    # origens (IP ou nome, sem porta) das sessões do ponto e a da sessão do pior estado; servem
    # ao histórico que junta todos os programas e origens do usuário
    hosts: list[str]
    worst_host: str | None


class SessionSample(TypedDict):
    """Uma leitura de uma sessão, para a visão aberta (não agrupada) do histórico."""

    sampled_at: str
    pid: int
    # programa e origem (sem porta) da sessão: o histórico do usuário inteiro mistura vários
    application: str
    client_host: str
    state: str
    seconds: int | None
    xact_seconds: int | None
    query: str
    rows_modified: int | None
    rows_locked: int | None
    tables_locked: int | None


class ClientHistory(TypedDict):
    connection_id: int
    user: str
    application: str | None
    client_host: str | None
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
        "max_rows": _clamp(store.get("sampling.max_rows"), *MAX_ROWS_RANGE, DEFAULT_MAX_ROWS),
    }


def set_settings(
    store: SettingsStore,
    *,
    interval_seconds: int | None = None,
    retention_days: int | None = None,
    max_rows: int | None = None,
) -> SamplingSettings:
    """Grava o que vier; fora da faixa levanta `ValueError`."""
    for name, value, (low, high) in (
        ("interval_seconds", interval_seconds, INTERVAL_RANGE),
        ("retention_days", retention_days, RETENTION_RANGE),
        ("max_rows", max_rows, MAX_ROWS_RANGE),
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


def _nullable(value: object) -> int | None:
    return None if value is None else int(str(value))


def _larger(current: int | None, value: object) -> int | None:
    if value is None:
        return current
    number = int(str(value))
    return number if current is None or number > current else current


@dataclass
class _Bucket:
    """Amostras de um ponto da linha do tempo."""

    per_sample: dict[str, dict[str, int]] = field(default_factory=dict)
    pids: set[int] = field(default_factory=set)
    max_seconds: int | None = None
    max_xact: int | None = None
    rollback_seconds: int | None = None
    max_rows_modified: int | None = None
    max_rows_locked: int | None = None
    max_tables_locked: int | None = None
    locked_pid: int | None = None
    locked_rank: tuple[int, int] = (-1, -1)
    query: str = ""
    query_pid: int | None = None
    query_state: str = ""
    worst_rank: int = len(STATE_ORDER)
    worst_seconds: int = -1
    worst_pid: int | None = None
    worst_host: str | None = None
    hosts: set[str] = field(default_factory=set)

    def add(self, row: sqlite3.Row, rollback_seconds: int | None = None) -> None:
        counts = self.per_sample.setdefault(row["sampled_at"], dict.fromkeys(STATE_ORDER, 0))
        state = row["state"] if row["state"] in counts else "other"
        counts[state] += 1
        self.pids.add(int(row["pid"]))
        host = row["client_host"] or ""
        if host:
            self.hosts.add(host)
        if rollback_seconds is not None and (
            self.rollback_seconds is None or rollback_seconds > self.rollback_seconds
        ):
            self.rollback_seconds = rollback_seconds
        self._add_locks(row)
        seconds, xact, query = row["seconds"], row["xact_seconds"], row["query"]
        rank = STATE_ORDER.index(state)
        held = int(seconds) if seconds is not None else 0
        # Estado, comando e durações do ponto vêm de UMA sessão: a do pior estado
        # (empate: a que está há mais tempo nele); `worst_pid` diz qual
        if rank < self.worst_rank or (rank == self.worst_rank and held > self.worst_seconds):
            self.worst_rank, self.worst_seconds, self.worst_pid = rank, held, int(row["pid"])
            self.worst_host = host or None
            self.max_seconds = None if seconds is None else int(seconds)
            self.max_xact = None if xact is None else int(xact)
            self.query, self.query_pid, self.query_state = query or "", int(row["pid"]), state

    def _add_locks(self, row: sqlite3.Row) -> None:
        modified, locked, tables = row["rows_modified"], row["rows_locked"], row["tables_locked"]
        self.max_rows_modified = _larger(self.max_rows_modified, modified)
        self.max_rows_locked = _larger(self.max_rows_locked, locked)
        self.max_tables_locked = _larger(self.max_tables_locked, tables)
        # a sessão mostrada é a que mais mexeu em linhas (travadas ou alteradas), depois em tabelas
        rank = (max(int(locked or 0), int(modified or 0)), int(tables or 0))
        if (locked is not None or tables is not None) and rank > self.locked_rank:
            self.locked_rank, self.locked_pid = rank, int(row["pid"])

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
            "rolling_back": peak["rolling_back"],
            "rollback_seconds": self.rollback_seconds,
            "max_rows_modified": self.max_rows_modified,
            "max_rows_locked": self.max_rows_locked,
            "max_tables_locked": self.max_tables_locked,
            "locked_pid": self.locked_pid,
            "state": worst,
            "max_seconds": self.max_seconds,
            "max_xact_seconds": self.max_xact,
            "query": self.query,
            "pids": sorted(self.pids),
            "worst_pid": self.worst_pid,
            "query_pid": self.query_pid,
            "query_state": self.query_state,
            "hosts": sorted(self.hosts),
            "worst_host": self.worst_host,
        }


MAX_SESSION_ROWS = 500


def _rollback_durations(rows: Sequence[sqlite3.Row]) -> dict[int, int]:
    """Duração de cada rollback, por posição da leitura em `rows`.

    Um rollback é a sequência de leituras seguidas de uma mesma sessão em `rolling_back`. A duração
    vai da primeira à última leitura mais um intervalo (o menor espaço visto entre leituras), então
    é o mínimo que o app conseguiu ver: se ele não estava aberto no começo, o rollback durou mais.
    """
    moments = sorted({row["sampled_at"] for row in rows})
    gaps = [int((_parse(b) - _parse(a)).total_seconds()) for a, b in itertools.pairwise(moments)]
    step = min((g for g in gaps if g > 0), default=DEFAULT_INTERVAL_SECONDS)
    runs: dict[int, list[int]] = {}  # pid -> posições da sequência em andamento
    finished: list[list[int]] = []
    for n, row in enumerate(rows):
        pid = int(row["pid"])
        if row["state"] == "rolling_back":
            runs.setdefault(pid, []).append(n)
        elif pid in runs:
            finished.append(runs.pop(pid))
    finished.extend(runs.values())
    durations: dict[int, int] = {}
    for run in finished:
        first, last = _parse(rows[run[0]]["sampled_at"]), _parse(rows[run[-1]]["sampled_at"])
        seconds = int((last - first).total_seconds()) + step
        for n in run:
            durations[n] = seconds
    return durations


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
                    s["trx_rows_modified"],
                    s["trx_rows_locked"],
                    s["trx_tables_locked"],
                )
            )
        with self.db.transaction() as conn:
            conn.executemany(
                "INSERT INTO client_samples (connection_id, sampled_at, pid, user_name, "
                "application, client_host, database_name, state, seconds, xact_seconds, query, "
                "rows_modified, rows_locked, tables_locked) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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

    def compact(self, now: dt.datetime, older_than_hours: int = COMPACT_AFTER_HOURS) -> int:
        """Agrega as amostras mais velhas que `older_than_hours`.

        Fica uma linha por sessão (pid), estado e janela de 10 minutos, a de maior duração, então
        a linha do tempo antiga continua mostrando o pior caso, com 1/20 das linhas (30 s).
        """
        cutoff = _iso(now - dt.timedelta(hours=older_than_hours))
        with self.db.transaction() as conn:
            return conn.execute(
                "DELETE FROM client_samples WHERE sampled_at < ? AND id NOT IN ("
                "SELECT id FROM (SELECT id, max(" + _KEEP_RANK + ") FROM client_samples "
                "WHERE sampled_at < ? GROUP BY connection_id, pid, user_name, application, "
                "client_host, state, substr(sampled_at, 1, 15)))",
                (cutoff, cutoff),
            ).rowcount

    def enforce_limit(self, max_rows: int) -> int:
        """Se passou de `max_rows`, apaga as mais antigas até sobrar 90% do limite."""
        total = self.count()
        if total <= max_rows:
            return 0
        excess = total - int(max_rows * LIMIT_TRIM_TO)
        with self.db.transaction() as conn:
            return conn.execute(
                "DELETE FROM client_samples WHERE id IN "
                "(SELECT id FROM client_samples ORDER BY sampled_at, id LIMIT ?)",
                (excess,),
            ).rowcount

    def maintain(self, now: dt.datetime, retention_days: int, max_rows: int) -> MaintenanceResult:
        """Retenção, compactação e limite de linhas; VACUUM só depois de uma limpeza grande."""
        expired = self.purge(now, retention_days)
        compacted = self.compact(now)
        trimmed = self.enforce_limit(max_rows)
        vacuumed = expired + compacted + trimmed >= VACUUM_AFTER_ROWS
        if vacuumed:
            self.db.vacuum()
        return {
            "expired": expired,
            "compacted": compacted,
            "trimmed": trimmed,
            "vacuumed": vacuumed,
        }

    def clear(self, connection_id: int | None = None) -> int:
        """Apaga o histórico de uma conexão (ou de todas) e compacta o arquivo se foi muito."""
        with self.db.transaction() as conn:
            if connection_id is None:
                deleted = conn.execute("DELETE FROM client_samples").rowcount
            else:
                deleted = conn.execute(
                    "DELETE FROM client_samples WHERE connection_id = ?", (connection_id,)
                ).rowcount
        if deleted >= VACUUM_AFTER_ROWS:
            self.db.vacuum()
        return deleted

    def stats(self, max_rows: int = DEFAULT_MAX_ROWS) -> HistoryStats:
        rows = self.db.query(
            "SELECT connection_id, count(*) AS n, min(sampled_at) AS oldest, "
            "max(sampled_at) AS newest, sum(length(user_name) + length(application) + "
            "length(client_host) + length(database_name) + length(state) + length(query)) "
            "AS text_bytes FROM client_samples GROUP BY connection_id ORDER BY connection_id"
        )
        connections: list[ConnectionHistoryStats] = [
            {
                "connection_id": int(r["connection_id"]),
                "rows": int(r["n"]),
                "estimated_bytes": int(r["text_bytes"] or 0) + int(r["n"]) * ROW_OVERHEAD_BYTES,
                "oldest": r["oldest"],
                "newest": r["newest"],
            }
            for r in rows
        ]
        db_bytes, reclaimable = self.db.file_stats()
        return {
            "rows": sum(c["rows"] for c in connections),
            "estimated_bytes": sum(c["estimated_bytes"] for c in connections),
            "db_bytes": db_bytes,
            "reclaimable_bytes": reclaimable,
            "max_rows": max_rows,
            "connections": connections,
        }

    def users_seen(self, connection_id: int) -> dict[str, tuple[dt.datetime, dt.datetime]]:
        """Por usuário, a primeira e a última amostra em que ele apareceu (histórico local)."""
        rows = self.db.query(
            "SELECT user_name, min(sampled_at) AS first, max(sampled_at) AS last "
            "FROM client_samples WHERE connection_id = ? AND user_name <> '' GROUP BY user_name",
            (connection_id,),
        )
        return {r["user_name"]: (_parse(r["first"]), _parse(r["last"])) for r in rows}

    def clients_seen(self, connection_id: int) -> list[SeenClient]:
        """Clientes gravados no histórico da conexão, do visto há menos tempo ao mais antigo.

        vale para quem não tem sessão aberta agora; o histórico guarda só o que o app leu
        enquanto estava ligado, até a retenção.
        """
        rows = self.db.query(
            "SELECT user_name, application, client_host, min(sampled_at) AS first, "
            "max(sampled_at) AS last, count(*) AS n FROM client_samples "
            "WHERE connection_id = ? AND user_name <> '' "
            "GROUP BY user_name, application, client_host ORDER BY last DESC, user_name",
            (connection_id,),
        )
        return [
            {
                "user": r["user_name"],
                "application": r["application"] or "",
                "client_host": r["client_host"] or "",
                "first_seen": r["first"],
                "last_seen": r["last"],
                "samples": int(r["n"]),
            }
            for r in rows
        ]

    def peak_sessions(self, connection_id: int) -> tuple[int, str, str] | None:
        """Maior número de sessões vistas numa amostra: (pico, quando, início do histórico).

        Só conta com o app aberto e, depois da compactação, o número por janela de 10
        minutos é uma aproximação. None quando ainda não há amostras.
        """
        rows = self.db.query(
            "SELECT sampled_at, count(*) AS n FROM client_samples WHERE connection_id = ? "
            "GROUP BY sampled_at ORDER BY n DESC, sampled_at DESC LIMIT 1",
            (connection_id,),
        )
        if not rows:
            return None
        oldest = self.db.query(
            "SELECT min(sampled_at) FROM client_samples WHERE connection_id = ?", (connection_id,)
        )[0][0]
        return int(rows[0]["n"]), str(rows[0]["sampled_at"]), str(oldest)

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
        where, key_args = _key_filter(key)
        rows = self.db.query(
            "SELECT sampled_at, pid, application, client_host, state, seconds, xact_seconds, "
            "query, rows_modified, rows_locked, tables_locked FROM client_samples "
            f"WHERE connection_id = ? AND {where} "
            "AND sampled_at >= ? AND sampled_at <= ? ORDER BY sampled_at, pid LIMIT ?",
            (connection_id, *key_args, _iso(since), _iso(until), MAX_HISTORY_ROWS + 1),
        )
        truncated = len(rows) > MAX_HISTORY_ROWS
        rows = rows[:MAX_HISTORY_ROWS]
        span = max(1, int((until - since).total_seconds()))
        bucket_seconds = bucket_size(span)
        rollbacks = _rollback_durations(rows)
        buckets: dict[int, _Bucket] = {}
        for n, row in enumerate(rows):
            at = _parse(row["sampled_at"])
            index = int((at - since).total_seconds()) // bucket_seconds
            buckets.setdefault(index, _Bucket()).add(row, rollbacks.get(n))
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

    def session_samples(
        self,
        connection_id: int,
        key: ClientKey,
        *,
        since: dt.datetime,
        until: dt.datetime,
        pid: int | None = None,
    ) -> tuple[list[SessionSample], bool]:
        """Uma linha por sessão e leitura do cliente (visão aberta), da mais nova à mais antiga.

        `pid` filtra uma sessão; `since` e `until` limitam o intervalo (por exemplo, um ponto da
        linha do tempo agrupada). Devolve as linhas e se passou do limite de linhas.
        """
        where, key_args = _key_filter(key)
        sql = (
            "SELECT sampled_at, pid, application, client_host, state, seconds, xact_seconds, "
            "query, rows_modified, rows_locked, tables_locked FROM client_samples "
            f"WHERE connection_id = ? AND {where} "
            "AND sampled_at >= ? AND sampled_at <= ?"
        )
        args: list[object] = [connection_id, *key_args, _iso(since), _iso(until)]
        if pid is not None:
            sql += " AND pid = ?"
            args.append(pid)
        sql += " ORDER BY sampled_at DESC, pid LIMIT ?"
        args.append(MAX_SESSION_ROWS + 1)
        rows = self.db.query(sql, tuple(args))
        out: list[SessionSample] = [
            {
                "sampled_at": row["sampled_at"],
                "pid": int(row["pid"]),
                "application": row["application"] or "",
                "client_host": row["client_host"] or "",
                "state": row["state"],
                "seconds": None if row["seconds"] is None else int(row["seconds"]),
                "xact_seconds": None if row["xact_seconds"] is None else int(row["xact_seconds"]),
                "query": row["query"] or "",
                "rows_modified": _nullable(row["rows_modified"]),
                "rows_locked": _nullable(row["rows_locked"]),
                "tables_locked": _nullable(row["tables_locked"]),
            }
            for row in rows[:MAX_SESSION_ROWS]
        ]
        return out, len(rows) > MAX_SESSION_ROWS
