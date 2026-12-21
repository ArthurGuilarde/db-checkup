"""Coleta das execuções das consultas acompanhadas, junto da rodada da amostragem.

Chamada pelo `Sampler` a cada leitura, só quando a conexão tem acompanhamento ativo; sem
isso não lê nada do servidor além do que a amostragem já lê.

- MySQL: execuções terminadas de `events_statements_history` (e `_long`), sem repetir
  (THREAD_ID, EVENT_ID); o que o COUNT_STAR de `events_statements_summary_by_digest` mostra a mais
  vira um lote com média.
- PostgreSQL: a diferença de `pg_stat_statements` entre leituras vira um lote com média; uma
  sessão vista rodando vira uma execução, com a duração medida quando ela some.
- Linhas e tabelas travadas: o maior valor visto nas sessões lidas pela amostragem enquanto a
  execução rodava.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, TypedDict

from dbcheckup.clients import QUERY_MAX_CHARS, ClientSession
from dbcheckup.dbaccess import DbAccessError, Session
from dbcheckup.queries.reader import (
    _MY_SYSTEM_SCHEMAS,
    _MY_SYSTEM_TEXT,
    _PG_SYSTEM_TEXT,
    _key,
    _tables,
    digest_maybe_cut,
)
from dbcheckup.tracking.sources import SourceStatus, probe_sources
from dbcheckup.tracking.store import (
    ActiveTracking,
    NewExecution,
    Tracking,
    TrackingStore,
    Version,
    VersionInput,
)
from dbcheckup.tracking.textnorm import normalize, same_statement, same_target, write_target

log = logging.getLogger(__name__)

#: o texto de uma sessão sai cortado neste tamanho (`clients.reader`)
SESSION_QUERY_CHARS = QUERY_MAX_CHARS
#: a cada tantas rodadas confere se há versão nova ou sugestão (consulta ao servidor)
DISCOVER_EVERY = 4
#: a cada tantas rodadas relê o que o servidor tem ligado
PROBE_EVERY = 20
#: duas leituras com início da consulta mais perto que isto são a mesma execução (segundos)
SAME_RUN_SLACK = 2.0
#: quanto tempo se guarda o pico de travas de uma execução que já sumiu da lista de sessões
PEAK_KEEP = dt.timedelta(minutes=10)
MAX_PEAKS = 500
#: sem o id da sessão (a conexão já fechou), o pico vale para a execução da mesma versão que
#: começou até tantos segundos antes ou depois (a leitura das sessões só vê de tempos em tempos)
PEAK_MATCH_SLACK = 5.0
MAX_CANDIDATES = 200
_PICOS = 1e9  # picossegundos por milissegundo
_WORD = re.compile(r"[A-Za-z0-9_]{3,}")

_MY_UPTIME = (
    "SELECT CAST(VARIABLE_VALUE AS DECIMAL(20, 3)) FROM performance_schema.global_status "
    "WHERE VARIABLE_NAME = 'Uptime'"
)


def _history_sql(table: str, count: int) -> str:
    marks = ", ".join(["%s"] * count)
    return (
        "SELECT h.THREAD_ID, h.EVENT_ID, h.DIGEST, h.TIMER_END, h.TIMER_WAIT, h.ROWS_EXAMINED, "
        "h.ROWS_SENT, h.ROWS_AFFECTED, t.PROCESSLIST_ID "
        f"FROM performance_schema.{table} h "
        "LEFT JOIN performance_schema.threads t ON t.THREAD_ID = h.THREAD_ID "
        f"WHERE h.DIGEST IN ({marks}) AND h.END_EVENT_ID IS NOT NULL"
    )


def _summary_sql(count: int) -> str:
    marks = ", ".join(["%s"] * count)
    return (
        "SELECT DIGEST, SUM(COUNT_STAR), SUM(SUM_TIMER_WAIT), SUM(SUM_ROWS_EXAMINED), "
        "SUM(SUM_ROWS_SENT) FROM performance_schema.events_statements_summary_by_digest "
        f"WHERE DIGEST IN ({marks}) GROUP BY DIGEST"
    )


_MY_FIND = (
    "SELECT DIGEST, SCHEMA_NAME, DIGEST_TEXT, COUNT_STAR, SUM_TIMER_WAIT, MAX_TIMER_WAIT, "
    "SUM_ROWS_EXAMINED FROM performance_schema.events_statements_summary_by_digest "
    f"WHERE DIGEST IS NOT NULL AND DIGEST_TEXT IS NOT NULL AND LOCATE(%s, LOWER(DIGEST_TEXT)) > 0 "
    f"LIMIT {MAX_CANDIDATES}"
)


def _pg_columns(major: int) -> tuple[str, str]:
    return ("total_exec_time", "max_exec_time") if major >= 13 else ("total_time", "max_time")  # noqa: PLR2004


def _pg_summary_sql(major: int) -> str:
    total, _ = _pg_columns(major)
    return (
        f"SELECT queryid::text, sum(calls), sum({total}), sum(rows), "
        "sum(shared_blks_hit + shared_blks_read) FROM pg_stat_statements "
        "WHERE queryid::text = ANY(%s) GROUP BY queryid"
    )


def _pg_find_sql(major: int) -> str:
    total, high = _pg_columns(major)
    return (
        f"SELECT queryid::text, query, sum(calls), sum({total}), max({high}), "
        "sum(shared_blks_hit + shared_blks_read) FROM pg_stat_statements "
        "WHERE queryid IS NOT NULL AND query <> '<insufficient privilege>' "
        "AND strpos(lower(query), %s) > 0 GROUP BY queryid, query "
        f"LIMIT {MAX_CANDIDATES}"
    )


_PG_QUERY_IDS = (
    "SELECT pid, query_id::text FROM pg_catalog.pg_stat_activity "
    "WHERE state = 'active' AND query_id IS NOT NULL AND backend_type = 'client backend'"
)


@dataclass
class _Run:
    """Uma execução vista rodando numa sessão, até ela terminar."""

    tracking_id: int
    version_id: int
    digest: str | None
    started_at: dt.datetime
    rows_locked: int | None = None
    tables_locked: int | None = None


@dataclass
class _Acc:
    """O que já foi gravado execução a execução desde a última leitura dos contadores."""

    count: int = 0
    ms: float = 0.0
    rows_read: int = 0
    rows_sent: int = 0


class CollectorStatus(TypedDict):
    last_round_at: str | None
    rounds: int
    notes: list[str]
    last_error: str | None


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return "" if value is None else str(value)


def _larger(a: int | None, b: int | None) -> int | None:
    if b is None:
        return a
    return b if a is None or b > a else a


def _token(text: str) -> str:
    """A palavra mais longa do texto, em minúsculas: serve de filtro barato no servidor."""
    words = _WORD.findall(text)
    return max(words, key=len).lower() if words else ""


Target = tuple[Tracking, Version]


class TrackingCollector:
    """O estado da coleta de uma conexão. Uma instância por amostragem (não é thread-safe)."""

    def __init__(
        self, connection_id: int, store: TrackingStore, *, discover_every: int = DISCOVER_EVERY
    ) -> None:
        self.connection_id = connection_id
        self._store = store
        self._discover_every = max(1, discover_every)
        self.rounds = 0
        self.last_round_at: dt.datetime | None = None
        self.notes: list[str] = []
        self.last_error: str | None = None
        self._status: SourceStatus | None = None
        self._base: dict[str, tuple[int, float, int, int]] = {}
        self._indiv: dict[str, _Acc] = defaultdict(_Acc)
        self._running: dict[int, _Run] = {}
        # (pid, versão) -> (linhas travadas, tabelas travadas, quando sumiu, quando começou)
        self._peaks: dict[
            tuple[int, int], tuple[int | None, int | None, dt.datetime, dt.datetime]
        ] = {}
        self._previous_at: dt.datetime | None = None
        self._norm: dict[str, str] = {}

    # --- API ---------------------------------------------------------------------------------

    def status(self) -> CollectorStatus:
        return {
            "last_round_at": self.last_round_at.isoformat(timespec="seconds")
            if self.last_round_at
            else None,
            "rounds": self.rounds,
            "notes": list(self.notes),
            "last_error": self.last_error,
        }

    def maintain(
        self, now: dt.datetime, retention_days: int, max_rows: int, *, full: bool = False
    ) -> None:
        """Guarda e tamanho do histórico (Configurações): vale também para as execuções."""
        self._store.purge(now, retention_days)
        if full:
            self._store.enforce_limit(max_rows)

    def collect(self, session: Session, now: dt.datetime, sessions: list[ClientSession]) -> None:
        """Uma rodada. Erros do servidor viram nota (`notes`) e não derrubam a amostragem."""
        active = self._store.active(self.connection_id)
        if not active:
            self._reset()
            return
        self.rounds += 1
        self.notes = []
        self.last_error = None
        targets: dict[str, list[Target]] = defaultdict(list)
        entries: list[Target] = []
        for item in active:
            for version in item["versions"]:
                entries.append((item["tracking"], version))
                if version["digest"]:
                    targets[version["digest"]].append((item["tracking"], version))
        engine = session.server_version.engine
        try:
            status = self._probe(session)
            self.notes += status["missing"] + status["notes"]
            query_ids = self._query_ids(session) if engine == "postgresql" else {}
            self._observe(engine, entries, sessions, query_ids, now)
            if engine == "mysql":
                self._mysql(session, now, targets)
            else:
                self._postgres(session, now, targets)
            if self.rounds % self._discover_every == 1 or self._discover_every == 1:
                self._discover(session, engine, active)
        except DbAccessError as exc:
            self.last_error = exc.kind
            log.info("coleta do acompanhamento falhou: %s", exc.detail)
        self._indiv.clear()
        self._previous_at = now
        self.last_round_at = now
        if not any(v["digest"] for _, v in entries):
            self.notes.append("no_digest")

    # --- estado ------------------------------------------------------------------------------

    def _reset(self) -> None:
        self._base.clear()
        self._indiv.clear()
        self._running.clear()
        self._peaks.clear()
        self._previous_at = None
        self._status = None

    # --- sessões rodando ---------------------------------------------------------------------

    def _query_ids(self, session: Session) -> dict[int, str]:
        if session.server_version.major < 14:  # noqa: PLR2004
            return {}
        try:
            rows = session.fetch_all(_PG_QUERY_IDS)
        except DbAccessError:
            return {}
        return {_int(r[0]): _text(r[1]) for r in rows if _text(r[1]) not in ("", "0")}

    def _normalized(self, text: str) -> str:
        found = self._norm.get(text)
        if found is None:
            if len(self._norm) > 1000:  # noqa: PLR2004
                self._norm.clear()
            found = self._norm[text] = normalize(text)
        return found

    def _match(
        self, entries: list[Target], s: ClientSession, query_id: str | None
    ) -> Target | None:
        if query_id:
            for target in entries:
                if target[1]["digest"] == query_id:
                    return target
        wanted = self._normalized(s["query"])
        # o leitor diz quando o texto veio cortado (pelo servidor ou pelo app)
        cut = s.get("query_cut") is not None or len(s["query"]) >= SESSION_QUERY_CHARS
        for target in entries:
            version = target[1]
            if same_statement(
                wanted,
                self._normalized(version["sql"]),
                a_truncated=cut,
                b_truncated=digest_maybe_cut(version["sql"]),
            ):
                return target
        return None

    def _observe(
        self,
        engine: str,
        entries: list[Target],
        sessions: list[ClientSession],
        query_ids: dict[int, str],
        now: dt.datetime,
    ) -> None:
        seen: set[int] = set()
        for s in sessions:
            if s["state"] != "active" or not s["query"]:
                continue
            hit = self._match(entries, s, query_ids.get(s["pid"]))
            if hit is None:
                continue
            tracking, version = hit
            started = now - dt.timedelta(seconds=s["query_seconds"] or 0)
            run = self._running.get(s["pid"])
            if run is not None and (
                run.version_id != version["id"]
                or (started - run.started_at).total_seconds() > SAME_RUN_SLACK
            ):
                self._finish(engine, s["pid"], run, now)
                run = None
            if run is None:
                run = self._running[s["pid"]] = _Run(
                    tracking["id"], version["id"], version["digest"], started
                )
            run.rows_locked = _larger(run.rows_locked, s["trx_rows_locked"])
            run.tables_locked = _larger(run.tables_locked, s["trx_tables_locked"])
            seen.add(s["pid"])
        for pid in [p for p in self._running if p not in seen]:
            self._finish(engine, pid, self._running.pop(pid), now)
        stale = [k for k, v in self._peaks.items() if now - v[2] > PEAK_KEEP]
        for key in stale:
            del self._peaks[key]
        while len(self._peaks) > MAX_PEAKS:
            del self._peaks[next(iter(self._peaks))]

    def _history_ok(self, engine: str) -> bool:
        return engine == "mysql" and bool(
            self._status and self._status["history"] and self._status["available"]
        )

    def _finish(self, engine: str, pid: int, run: _Run, now: dt.datetime) -> None:
        """A execução vista rodando sumiu da lista de sessões."""
        self._running.pop(pid, None)
        if self._history_ok(engine):
            # a execução de verdade vem do histórico do servidor; aqui só fica o pico de travas
            self._peaks[(pid, run.version_id)] = (
                run.rows_locked,
                run.tables_locked,
                now,
                run.started_at,
            )
            return
        ms = max(0.0, (now - run.started_at).total_seconds() * 1000)
        item: NewExecution = {
            "version_id": run.version_id,
            "started_at": run.started_at,
            "ended_at": now,
            "duration_ms": ms,
            "rows_locked": run.rows_locked,
            "tables_locked": run.tables_locked,
            "session_pid": pid,
            "origin": "execution",
            "batch_count": 1,
            "source_key": f"r:{pid}:{run.started_at.isoformat(timespec='seconds')}",
        }
        fresh = self._store.record_executions(self.connection_id, run.tracking_id, [item])
        if fresh and fresh[0]:
            self._store.touch_version(run.version_id, now)
            if run.digest:
                acc = self._indiv[run.digest]
                acc.count += 1
                acc.ms += ms

    # --- MySQL -------------------------------------------------------------------------------

    def _probe(self, session: Session) -> SourceStatus:
        if self._status is None or self.rounds % PROBE_EVERY == 1:
            self._status = probe_sources(session)
        return self._status

    def _mysql(self, session: Session, now: dt.datetime, targets: dict[str, list[Target]]) -> None:
        status = self._probe(session)
        digests = list(targets)
        if not digests or "digest_off" in status["missing"]:
            return
        tables = [
            t
            for t, on in (
                ("events_statements_history", status["history_short"]),
                ("events_statements_history_long", status["history_long"]),
            )
            if on
        ]
        if tables:
            self._mysql_history(session, now, targets, digests, tables)
        self._mysql_summary(session, now, digests, targets)

    def _mysql_history(
        self,
        session: Session,
        now: dt.datetime,
        targets: dict[str, list[Target]],
        digests: list[str],
        tables: list[str],
    ) -> None:
        uptime_rows = session.fetch_all(_MY_UPTIME)
        uptime = float(uptime_rows[0][0]) if uptime_rows and uptime_rows[0][0] is not None else None
        for table in tables:
            rows = session.fetch_all(_history_sql(table, len(digests)), tuple(digests))
            for row in rows:
                self._mysql_execution(row, now, uptime, targets)

    def _peak_near(
        self, version_id: int, started: dt.datetime, now: dt.datetime
    ) -> tuple[int | None, tuple[int | None, int | None, dt.datetime, dt.datetime] | None]:
        """O pico de travas da execução da mesma versão que começou perto de `started`."""
        gap = (now - self._previous_at).total_seconds() if self._previous_at else 0.0
        slack = PEAK_MATCH_SLACK + max(0.0, gap)
        best: tuple[int, int] | None = None
        best_diff = slack
        for key, value in self._peaks.items():
            if key[1] != version_id:
                continue
            diff = abs((value[3] - started).total_seconds())
            if diff <= best_diff:
                best, best_diff = key, diff
        if best is None:
            return None, None
        return best[0], self._peaks.pop(best)

    def _mysql_execution(
        self,
        row: tuple[Any, ...],
        now: dt.datetime,
        uptime: float | None,
        targets: dict[str, list[Target]],
    ) -> None:
        thread, event, digest, timer_end, wait, examined, sent, affected, listed = row[:9]
        entries = targets.get(_text(digest))
        if not entries:
            return
        ms = _int(wait) / _PICOS
        age = max(0.0, (uptime - _int(timer_end) / 1e12)) if uptime is not None else 0.0
        ended = now - dt.timedelta(seconds=age)
        started = ended - dt.timedelta(milliseconds=ms)
        pid = None if listed is None else _int(listed)
        version_id = entries[0][1]["id"]
        peak = self._peaks.pop((pid, version_id), None) if pid is not None else None
        run = self._running.get(pid) if pid is not None else None
        if peak is None and run is None:
            # a conexão que rodou já fechou (sem PROCESSLIST_ID): casa pelo começo da execução
            near_pid, peak = self._peak_near(version_id, started, now)
            if pid is None:
                pid = near_pid
        locked: int | None = peak[0] if peak else None
        tables_locked: int | None = peak[1] if peak else None
        if run is not None and run.version_id == entries[0][1]["id"]:
            locked, tables_locked = (
                _larger(locked, run.rows_locked),
                _larger(tables_locked, run.tables_locked),
            )
        first = True
        for tracking, version in entries:
            item: NewExecution = {
                "version_id": version["id"],
                "started_at": started,
                "ended_at": ended,
                "duration_ms": ms,
                "rows_read": _int(examined),
                "rows_sent": _int(sent),
                "rows_affected": _int(affected),
                "rows_locked": locked,
                "tables_locked": tables_locked,
                "session_pid": pid,
                "origin": "execution",
                "batch_count": 1,
                "source_key": f"m:{_int(thread)}:{_int(event)}:{_int(timer_end)}",
            }
            fresh = self._store.record_executions(self.connection_id, tracking["id"], [item])
            if fresh and fresh[0]:
                self._store.touch_version(version["id"], ended)
                if first:
                    acc = self._indiv[_text(digest)]
                    acc.count += 1
                    acc.ms += ms
                    acc.rows_read += _int(examined)
                    acc.rows_sent += _int(sent)
            first = False

    def _mysql_summary(
        self,
        session: Session,
        now: dt.datetime,
        digests: list[str],
        targets: dict[str, list[Target]],
    ) -> None:
        rows = session.fetch_all(_summary_sql(len(digests)), tuple(digests))
        for digest, count, timer, examined, sent in rows:
            current = (_int(count), float(timer or 0) / _PICOS, _int(examined), _int(sent))
            self._batch(_text(digest), now, current, targets)

    # --- PostgreSQL --------------------------------------------------------------------------

    def _postgres(
        self, session: Session, now: dt.datetime, targets: dict[str, list[Target]]
    ) -> None:
        status = self._probe(session)
        digests = list(targets)
        if not digests or not status["available"]:
            return
        rows = session.fetch_all(_pg_summary_sql(session.server_version.major), (digests,))
        for digest, calls, total, returned, blocks in rows:
            current = (_int(calls), float(total or 0), _int(blocks), _int(returned))
            self._batch(_text(digest), now, current, targets)

    # --- lote --------------------------------------------------------------------------------

    def _batch(
        self,
        digest: str,
        now: dt.datetime,
        current: tuple[int, float, int, int],
        targets: dict[str, list[Target]],
    ) -> None:
        """O que o contador mostra a mais do que as execuções já gravadas vira um lote com média.

        `current` = (execuções, tempo total em ms, linhas lidas, linhas devolvidas). Contador que
        diminuiu é reset: recomeça a base, nunca gera número negativo."""
        base = self._base.get(digest)
        self._base[digest] = current
        acc = self._indiv.pop(digest, _Acc())
        if base is None or current[0] < base[0] or current[1] < base[1]:
            return
        remaining = (current[0] - base[0]) - acc.count
        if remaining <= 0:
            return
        total_ms = max(0.0, (current[1] - base[1]) - acc.ms)
        read = max(0, (current[2] - base[2]) - acc.rows_read) // remaining
        sent = max(0, (current[3] - base[3]) - acc.rows_sent) // remaining
        started = self._previous_at or now
        for tracking, version in targets.get(digest, []):
            item: NewExecution = {
                "version_id": version["id"],
                "started_at": started,
                "ended_at": now,
                "duration_ms": total_ms / remaining,
                "rows_read": read,
                "rows_sent": sent,
                "origin": "batch",
                "batch_count": remaining,
                "source_key": f"b:{now.isoformat(timespec='seconds')}:{digest}",
            }
            fresh = self._store.record_executions(self.connection_id, tracking["id"], [item])
            if fresh and fresh[0]:
                self._store.touch_version(version["id"], now)

    # --- versões novas e sugestões -------------------------------------------------------------

    def _discover(self, session: Session, engine: str, active: list[ActiveTracking]) -> None:
        """Modo trecho: digest novo com o trecho vira versão. Modo digest: digest novo que grava na
        mesma tabela de destino vira sugestão."""
        if engine == "postgresql" and not (self._status and self._status["available"]):
            return
        if engine == "mysql" and self._status and "digest_off" in self._status["missing"]:
            return
        for item in active:
            tracking, versions = item["tracking"], item["versions"]
            if tracking["mode"] == "text":
                self._discover_text(session, engine, tracking, versions)
            else:
                self._discover_target(session, engine, tracking, versions)

    def _discover_text(
        self, session: Session, engine: str, tracking: Tracking, versions: list[Version]
    ) -> None:
        wanted = normalize(tracking["snippet"])
        token = _token(tracking["snippet"])
        if not wanted or not token:
            return
        known = self._store.known_digests(tracking["id"])
        for found in self._find(session, engine, token):
            digest = found.get("digest")
            if not digest or digest in known or wanted not in normalize(found.get("sql", "")):
                continue
            self._store.add_version(tracking["id"], found)

    def _discover_target(
        self, session: Session, engine: str, tracking: Tracking, versions: list[Version]
    ) -> None:
        current = next((v for v in reversed(versions) if v["role"] == "current"), None)
        target = write_target(current["sql"]) if current else None
        if target is None:
            return
        known = self._store.known_digests(tracking["id"])
        for found in self._find(session, engine, target[1]):
            digest = found.get("digest")
            if not digest or digest in known:
                continue
            if same_target(target, write_target(found.get("sql", ""))):
                self._store.add_suggestion(tracking["id"], found)

    def _find(self, session: Session, engine: str, token: str) -> list[VersionInput]:
        """Digests do servidor cujo texto contém `token` (o filtro fino é feito aqui)."""
        out: list[VersionInput] = []
        seen: set[str] = set()
        if engine == "mysql":
            for digest, schema, text, calls, total, high, examined in session.fetch_all(
                _MY_FIND, (token,)
            ):
                sql, name = _text(text), _text(schema)
                if _text(digest) in seen or name.lower() in _MY_SYSTEM_SCHEMAS:
                    continue
                if _MY_SYSTEM_TEXT.search(sql):
                    continue
                seen.add(_text(digest))
                count = _int(calls)
                out.append(
                    {
                        "key": _key("mysql", name, None, sql),
                        "digest": _text(digest),
                        "schema": name,
                        "sql": sql,
                        "tables": _tables(sql),
                        "calls": count,
                        "mean_ms": round(float(total or 0) / _PICOS / count, 3) if count else 0.0,
                        "max_ms": round(float(high or 0) / _PICOS, 3),
                        "rows_read": _int(examined),
                    }
                )
            return out
        major = session.server_version.major
        for digest, query, calls, total, high, blocks in session.fetch_all(
            _pg_find_sql(major), (token,)
        ):
            sql = _text(query)
            if _text(digest) in seen or _PG_SYSTEM_TEXT.search(sql):
                continue
            seen.add(_text(digest))
            count = _int(calls)
            out.append(
                {
                    "key": _key("postgresql", "", None, sql),
                    "digest": _text(digest),
                    "schema": "",
                    "sql": sql,
                    "tables": _tables(sql),
                    "calls": count,
                    "mean_ms": round(float(total or 0) / count, 3) if count else 0.0,
                    "max_ms": round(float(high or 0), 3),
                    "rows_read": _int(blocks),
                }
            )
        return out
