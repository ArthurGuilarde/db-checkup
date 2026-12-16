"""Consultas de sessões conectadas por banco. Só leitura, com o tempo limite da sessão.

- PostgreSQL: `pg_stat_activity`, só `client backend` (fora processos internos).
- MySQL: `performance_schema.threads` (FOREGROUND, fora daemons), `session_connect_attrs`
  (programa) e `information_schema.INNODB_TRX` (transação aberta). Sessão parada mostra a última
  consulta (`events_statements_current`), como o PostgreSQL faz em `pg_stat_activity.query`.
A sessão do próprio app fica de fora. Para ver sessões de outros usuários, o usuário da conexão
precisa de `pg_read_all_stats` (PostgreSQL) ou `PROCESS` (MySQL); sem isso, o PostgreSQL esconde
a consulta dos outros e o MySQL mostra só as sessões do próprio usuário.
"""

from __future__ import annotations

from typing import Any, TypedDict

from dbcheckup.dbaccess import Session

MAX_SESSIONS = 1000

# estado normalizado, para a tela filtrar igual nos dois bancos; o texto do banco vai em state_raw
STATES = ("active", "idle", "idle_in_transaction", "other")


class ClientSession(TypedDict):
    pid: int
    user: str
    application: str
    client: str
    database: str
    state: str
    state_raw: str
    query: str
    query_seconds: int | None
    state_seconds: int | None
    xact_seconds: int | None
    connected_seconds: int | None
    wait: str
    # sessão aberta por este app (diagnóstico, amostragem, editor): sem ações
    own: bool


class Clients(TypedDict):
    engine: str
    sessions: list[ClientSession]
    truncated: bool


class NotReadOnlyError(Exception):
    """A leitura de clientes só roda em sessão somente leitura."""


_SECONDS = "greatest(0, extract(epoch FROM now() - {col}))::bigint"

_PG = f"""
SELECT a.pid, coalesce(a.usename, ''), coalesce(a.application_name, ''),
       coalesce(host(a.client_addr), 'local'), coalesce(a.datname, ''), coalesce(a.state, ''),
       left(coalesce(a.query, ''), 2000),
       CASE WHEN a.state = 'active' THEN {_SECONDS.format(col="a.query_start")} END,
       {_SECONDS.format(col="a.state_change")}, {_SECONDS.format(col="a.xact_start")},
       {_SECONDS.format(col="a.backend_start")},
       coalesce(a.wait_event_type || ': ' || a.wait_event, '')
FROM pg_catalog.pg_stat_activity a
WHERE a.backend_type = 'client backend' AND a.pid <> pg_catalog.pg_backend_pid()
ORDER BY a.backend_start, a.pid
LIMIT {MAX_SESSIONS + 1}
"""

_MY = f"""
SELECT t.processlist_id, COALESCE(t.processlist_user, ''), COALESCE(pa.attr_value, ''),
       COALESCE(t.processlist_host, ''), COALESCE(t.processlist_db, ''),
       COALESCE(t.processlist_command, ''), x.trx_mysql_thread_id IS NOT NULL,
       LEFT(COALESCE(t.processlist_info,
                     (SELECT es.sql_text FROM performance_schema.events_statements_current es
                       WHERE es.thread_id = t.thread_id ORDER BY es.event_id DESC LIMIT 1),
                     ''), 2000),
       COALESCE(t.processlist_time, 0),
       TIMESTAMPDIFF(SECOND, x.trx_started, NOW()), COALESCE(t.processlist_state, '')
FROM performance_schema.threads t
LEFT JOIN performance_schema.session_connect_attrs pa
  ON pa.processlist_id = t.processlist_id AND pa.attr_name = 'program_name'
LEFT JOIN information_schema.innodb_trx x ON x.trx_mysql_thread_id = t.processlist_id
WHERE t.type = 'FOREGROUND' AND t.processlist_id IS NOT NULL
  AND t.processlist_id <> CONNECTION_ID()
  AND COALESCE(t.processlist_command, '') NOT IN ('Daemon', 'Binlog Dump', 'Binlog Dump GTID')
ORDER BY t.processlist_id
LIMIT {MAX_SESSIONS + 1}
"""


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return "" if value is None else str(value)


def _seconds(value: Any) -> int | None:
    return None if value is None else max(0, int(value))


def pg_state(state: str) -> str:
    if state == "active":
        return "active"
    if state == "idle":
        return "idle"
    if state.startswith("idle in transaction"):
        return "idle_in_transaction"
    return "other"


def mysql_state(command: str, in_transaction: bool) -> str:
    if command in ("Query", "Execute"):
        return "active"
    if command == "Sleep":
        return "idle_in_transaction" if in_transaction else "idle"
    return "other"


def _pg_row(r: tuple[Any, ...]) -> ClientSession:
    raw = _text(r[5])
    return {
        "pid": int(r[0]),
        "user": _text(r[1]),
        "application": _text(r[2]),
        "client": _text(r[3]),
        "database": _text(r[4]),
        "state": pg_state(raw),
        "state_raw": raw,
        "query": _text(r[6]),
        "query_seconds": _seconds(r[7]),
        "state_seconds": _seconds(r[8]),
        "xact_seconds": _seconds(r[9]),
        "connected_seconds": _seconds(r[10]),
        "wait": _text(r[11]),
        "own": False,
    }


def _mysql_row(r: tuple[Any, ...]) -> ClientSession:
    command, in_trx = _text(r[5]), bool(r[6])
    state = mysql_state(command, in_trx)
    time_in_state = _seconds(r[8])
    detail = _text(r[10])
    return {
        "pid": int(r[0]),
        "user": _text(r[1]),
        "application": _text(r[2]),
        "client": _text(r[3]),
        "database": _text(r[4]),
        "state": state,
        "state_raw": f"{command} · {detail}" if detail else command,
        "query": _text(r[7]),
        "query_seconds": time_in_state if state == "active" else None,
        "state_seconds": time_in_state,
        "xact_seconds": _seconds(r[9]),
        # o MySQL não guarda o início da conexão numa visão simples; fica sem
        "connected_seconds": None,
        "wait": "",
        "own": False,
    }


def read_clients(session: Session) -> Clients:
    """Sessões conectadas no servidor da sessão. Levanta `DbAccessError` se a consulta falhar."""
    if not session.read_only:
        raise NotReadOnlyError("A leitura de clientes só roda em sessão somente leitura.")
    engine = session.server_version.engine
    if engine == "postgresql":
        sessions = [_pg_row(r) for r in session.fetch_all(_PG)]
    else:
        sessions = [_mysql_row(r) for r in session.fetch_all(_MY)]
    return {
        "engine": engine,
        "sessions": sessions[:MAX_SESSIONS],
        "truncated": len(sessions) > MAX_SESSIONS,
    }
