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
STATES = ("active", "idle", "idle_in_transaction", "rolling_back", "other")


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
    # MySQL: linhas alteradas e travadas pela transação aberta (INNODB_TRX); em rollback mostram o
    # tamanho do que está sendo desfeito
    trx_rows_modified: int | None
    trx_rows_locked: int | None
    # tabelas travadas pela transação aberta. MySQL: `trx_tables_locked` do INNODB_TRX.
    # PostgreSQL: aproximado, tabelas com lock de escrita em `pg_locks`; None sem transação
    trx_tables_locked: int | None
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
       coalesce(a.wait_event_type || ': ' || a.wait_event, ''),
       CASE WHEN a.xact_start IS NOT NULL THEN coalesce(l.tables, 0) END
FROM pg_catalog.pg_stat_activity a
LEFT JOIN (
  SELECT k.pid, count(DISTINCT k.relation) AS tables
  FROM pg_catalog.pg_locks k
  JOIN pg_catalog.pg_class c ON c.oid = k.relation AND c.relkind IN ('r', 'p', 'm')
  WHERE k.locktype = 'relation' AND k.granted
    AND k.mode IN ('RowShareLock', 'RowExclusiveLock', 'ShareUpdateExclusiveLock', 'ShareLock',
                   'ShareRowExclusiveLock', 'ExclusiveLock', 'AccessExclusiveLock')
    AND c.relnamespace NOT IN ('pg_catalog'::regnamespace, 'information_schema'::regnamespace)
  GROUP BY k.pid
) l ON l.pid = a.pid
WHERE a.backend_type = 'client backend' AND a.pid <> pg_catalog.pg_backend_pid()
ORDER BY a.backend_start, a.pid
LIMIT {MAX_SESSIONS + 1}
"""

# Segundos no estado atual. Sessão parada (Sleep): desde o FIM da última instrução, não desde o
# início dela nem desde uma mudança de estado do servidor. `processlist_time` às vezes passa
# do real (visto no 8.0.42 em produção, com uma sessão em rollback); usa-se o menor entre ele e o
# tempo desde `TIMER_END` da última instrução (picossegundos desde a partida do servidor).
_MY_SECONDS = """CASE WHEN t.processlist_command = 'Sleep' THEN COALESCE(
         LEAST(t.processlist_time,
               GREATEST(ROUND(
                 (SELECT CAST(g.variable_value AS DECIMAL(20, 3))
                    FROM performance_schema.global_status g WHERE g.variable_name = 'Uptime')
                 - (SELECT es.timer_end FROM performance_schema.events_statements_current es
                     WHERE es.thread_id = t.thread_id ORDER BY es.event_id DESC LIMIT 1) / 1e12
               ), 0)),
         t.processlist_time, 0)
       ELSE COALESCE(t.processlist_time, 0) END"""

_MY = f"""
SELECT t.processlist_id, COALESCE(t.processlist_user, ''), COALESCE(pa.attr_value, ''),
       COALESCE(t.processlist_host, ''), COALESCE(t.processlist_db, ''),
       COALESCE(t.processlist_command, ''), x.trx_mysql_thread_id IS NOT NULL,
       LEFT(COALESCE(t.processlist_info,
                     (SELECT es.sql_text FROM performance_schema.events_statements_current es
                       WHERE es.thread_id = t.thread_id ORDER BY es.event_id DESC LIMIT 1),
                     ''), 2000),
       {_MY_SECONDS},
       TIMESTAMPDIFF(SECOND, x.trx_started, NOW()), COALESCE(t.processlist_state, ''),
       x.trx_state, x.trx_rows_modified, x.trx_rows_locked, x.trx_tables_locked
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


def mysql_state(command: str, in_transaction: bool, trx_state: str = "") -> str:
    # transação sendo desfeita (por exemplo depois de um KILL): estado próprio, não "esquecida"
    if trx_state == "ROLLING BACK":
        return "rolling_back"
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
        "trx_rows_modified": None,
        "trx_rows_locked": None,
        "trx_tables_locked": None if r[12] is None else int(r[12]),
        "own": False,
    }


def _mysql_row(r: tuple[Any, ...]) -> ClientSession:
    command, in_trx = _text(r[5]), bool(r[6])
    state = mysql_state(command, in_trx, _text(r[11]))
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
        "trx_rows_modified": None if r[12] is None else int(r[12]),
        "trx_rows_locked": None if r[13] is None else int(r[13]),
        "trx_tables_locked": None if r[14] is None else int(r[14]),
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
