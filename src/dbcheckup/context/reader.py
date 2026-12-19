"""Leitura do contexto dos contadores: uptime, idade dos contadores e recursos ligados.

PostgreSQL: início do servidor (`pg_postmaster_start_time()`), idade dos contadores pelo
`pg_stat_database.stats_reset` do banco (sem reset, vale o início do servidor, como nas regras) e
se `pg_stat_statements` está instalada e carregada. MySQL: `Uptime` (os contadores do
`performance_schema` zeram a cada reinício, então a idade é o próprio uptime) e se
`performance_schema` e o esquema `sys` existem.

Achados de regras que dependem dos contadores (`COUNTER_RULES`) avisam quando a idade é menor que
o limite `counters_min_age_days`.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Literal, TypedDict

from dbcheckup.dbaccess import DbAccessError, ErrorKind, Session

#: regras cujo achado só vale com contadores acumulados por tempo suficiente
COUNTER_RULES: tuple[str, ...] = (
    "postgresql.indexes.unused",
    "postgresql.tables.seq_scan_heavy",
    "mysql.indexes.unused",
    "mysql.tables.full_scans",
)

DEFAULT_MIN_AGE_DAYS = 7.0

FeatureId = Literal["pg_stat_statements", "performance_schema", "sys_schema"]
FeatureState = Literal["on", "off", "unknown"]


class Feature(TypedDict):
    id: FeatureId
    state: FeatureState
    #: motivo quando não está ligado: not_installed, not_preloaded, missing, disabled, unreadable
    reason: str


class CounterContext(TypedDict):
    engine: str
    #: início do servidor (ISO 8601 UTC) e há quantos segundos
    started_at: str | None
    uptime_seconds: int | None
    #: desde quando os contadores acumulam e há quantos segundos
    counters_since: str | None
    counters_age_seconds: int | None
    #: stats_reset (PostgreSQL, o banco da conexão) | server_start | unknown
    counters_source: str
    #: limite (dias) abaixo do qual os achados que dependem dos contadores avisam
    min_age_days: float
    #: idade conhecida e menor que o limite
    young: bool
    features: list[Feature]
    #: regras que dependem dos contadores (os achados delas avisam quando `young`)
    counter_rules: list[str]


class NotReadOnlyError(Exception):
    """A leitura só roda em sessão somente leitura."""


def _num(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | Decimal):
        return int(value)
    try:
        return int(float(str(value)))
    except ValueError:
        return None


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return "" if value is None else str(value)


def _iso(moment: dt.datetime) -> str:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=dt.UTC)
    return moment.astimezone(dt.UTC).isoformat(timespec="seconds")


def _soft(session: Session, sql: str) -> list[tuple[Any, ...]] | None:
    """Lê sem derrubar o contexto: sem permissão ou consulta que falha vira `None`."""
    try:
        return session.fetch_all(sql)
    except DbAccessError as exc:
        if exc.kind in (ErrorKind.PERMISSION_DENIED, ErrorKind.QUERY_FAILED):
            return None
        raise


def _feature(feature_id: FeatureId, state: FeatureState, reason: str = "") -> Feature:
    return {"id": feature_id, "state": state, "reason": reason}


# --- PostgreSQL ----------------------------------------------------------------------------------

_PG_CLOCK = "SELECT pg_catalog.pg_postmaster_start_time(), pg_catalog.now()"
_PG_STATS_RESET = (
    "SELECT stats_reset FROM pg_catalog.pg_stat_database WHERE datname = current_database()"
)
_PG_PGSS = (
    "SELECT (SELECT count(*) FROM pg_catalog.pg_extension WHERE extname = 'pg_stat_statements'), "
    "(SELECT setting FROM pg_catalog.pg_settings WHERE name = 'shared_preload_libraries')"
)


def _pg_context(session: Session) -> dict[str, Any]:
    started: dt.datetime | None = None
    now: dt.datetime | None = None
    rows = _soft(session, _PG_CLOCK)
    if rows and isinstance(rows[0][0], dt.datetime) and isinstance(rows[0][1], dt.datetime):
        started, now = rows[0][0], rows[0][1]
    since = started
    source = "server_start" if started else "unknown"
    rows = _soft(session, _PG_STATS_RESET)
    if rows and isinstance(rows[0][0], dt.datetime):
        since, source = rows[0][0], "stats_reset"
    rows = _soft(session, _PG_PGSS)
    if rows is None:
        feature = _feature("pg_stat_statements", "unknown", "unreadable")
    elif not _num(rows[0][0]):
        feature = _feature("pg_stat_statements", "off", "not_installed")
    elif "pg_stat_statements" not in _text(rows[0][1]).replace('"', ""):
        feature = _feature("pg_stat_statements", "off", "not_preloaded")
    else:
        feature = _feature("pg_stat_statements", "on")
    return {
        "started": started,
        "now": now,
        "since": since,
        "source": source,
        "features": [feature],
    }


# --- MySQL ---------------------------------------------------------------------------------------

_MY_UPTIME = "SHOW GLOBAL STATUS WHERE Variable_name = 'Uptime'"
_MY_PS = "SELECT @@global.performance_schema"
_MY_SYS = "SELECT COUNT(*) FROM information_schema.SCHEMATA WHERE SCHEMA_NAME = 'sys'"


def _my_context(session: Session) -> dict[str, Any]:
    now = dt.datetime.now(dt.UTC)
    uptime: int | None = None
    rows = _soft(session, _MY_UPTIME)
    if rows:
        uptime = _num(rows[0][1])
    started = now - dt.timedelta(seconds=uptime) if uptime is not None else None
    rows = _soft(session, _MY_PS)
    if rows is None:
        ps = _feature("performance_schema", "unknown", "unreadable")
    elif _num(rows[0][0]):
        ps = _feature("performance_schema", "on")
    else:
        ps = _feature("performance_schema", "off", "disabled")
    rows = _soft(session, _MY_SYS)
    if rows is None:
        sys_feature = _feature("sys_schema", "unknown", "unreadable")
    elif _num(rows[0][0]):
        sys_feature = _feature("sys_schema", "on")
    else:
        sys_feature = _feature("sys_schema", "off", "missing")
    return {
        "started": started,
        "now": now,
        "since": started,
        "source": "server_start" if started else "unknown",
        "features": [ps, sys_feature],
    }


def read_context(session: Session, min_age_days: float = DEFAULT_MIN_AGE_DAYS) -> CounterContext:
    """Uptime, idade dos contadores e recursos ligados do servidor (só sessão somente leitura)."""
    if not session.read_only:
        raise NotReadOnlyError("A leitura do contexto só roda em sessão somente leitura.")
    engine = "postgresql" if session.server_version.product == "postgresql" else "mysql"
    raw = _pg_context(session) if engine == "postgresql" else _my_context(session)
    started: dt.datetime | None = raw["started"]
    now: dt.datetime | None = raw["now"]
    since: dt.datetime | None = raw["since"]
    uptime = max(0, int((now - started).total_seconds())) if started and now else None
    age = max(0, int((now - since).total_seconds())) if since and now else None
    return {
        "engine": engine,
        "started_at": _iso(started) if started else None,
        "uptime_seconds": uptime,
        "counters_since": _iso(since) if since else None,
        "counters_age_seconds": age,
        "counters_source": raw["source"],
        "min_age_days": float(min_age_days),
        "young": age is not None and age < float(min_age_days) * 86_400,
        "features": raw["features"],
        "counter_rules": [r for r in COUNTER_RULES if r.startswith(f"{engine}.")],
    }
