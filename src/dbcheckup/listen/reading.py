"""Leitura de quem toca um conjunto de tabelas agora: sessões, locks e esperas.

Só lê, em sessão somente leitura (ADR-008). O que o servidor não deixa ver vira um aviso em
`notes`, nunca um erro: a escuta continua com o que dá para ler.
"""

from __future__ import annotations

import contextlib
from typing import Any, Literal, TypedDict

from dbcheckup.clients import ClientSession, read_clients
from dbcheckup.dbaccess import DbAccessError, Session
from dbcheckup.server import extract_tables

# kind de um evento: a sessão cita a tabela no SQL, segura lock, espera lock, ou o mesmo em metadata
EventKind = Literal["access", "lock", "wait", "mdl", "mdl_wait"]
EVENT_KINDS: tuple[str, ...] = ("access", "lock", "wait", "mdl", "mdl_wait")

HIDDEN_TEXT = "<insufficient privilege>"
MAX_SQL_CHARS = 500


class ListenEvent(TypedDict):
    kind: str
    #: "schema.tabela"
    table: str
    pid: int
    user: str
    host: str
    application: str
    state: str
    #: modo do lock (AccessExclusiveLock, SHARED_WRITE...) ou vazio
    detail: str
    sql: str


class Sources(TypedDict):
    """O que o servidor deixa ler, para a tela avisar o que falta."""

    #: pg_locks / performance_schema.metadata_locks e data_locks
    locks: bool
    #: pg_stat_statements / events_statements_summary_by_digest
    statements: bool
    #: pg_stat_user_tables / table_io_waits_summary_by_table
    io: bool


class Collected(TypedDict):
    events: list[ListenEvent]
    #: códigos dos avisos: locks_unavailable, query_hidden
    notes: list[str]


def split_key(key: str) -> tuple[str, str]:
    """`shop.orders` -> ("shop", "orders"); sem ponto -> ("", nome)."""
    schema, _, name = key.rpartition(".")
    return schema, name


def table_key(schema: str, name: str) -> str:
    return f"{schema}.{name}" if schema else name


def wanted_tables(keys: list[str]) -> list[tuple[str, str]]:
    return [split_key(k) for k in keys]


def match_table(wanted: list[tuple[str, str]], schema: str, name: str) -> str | None:
    """A chave "schema.tabela" do conjunto a que (schema, name) pertence, ou None.

    `schema` vazio (SQL sem prefixo) casa só pelo nome; o resultado é sempre a chave do conjunto.
    """
    for w_schema, w_name in wanted:
        if w_name.lower() != name.lower():
            continue
        if not schema or not w_schema or w_schema.lower() == schema.lower():
            return table_key(w_schema, w_name)
    return None


def tables_in_sql(sql: str, wanted: list[tuple[str, str]]) -> list[str]:
    """Tabelas do conjunto que o SQL cita (leitura aproximada do texto)."""
    found: list[str] = []
    for schema, name in extract_tables(sql):
        key = match_table(wanted, schema, name)
        if key and key not in found:
            found.append(key)
    return found


def _event(kind: str, table: str, s: ClientSession | None, pid: int, detail: str) -> ListenEvent:
    return {
        "kind": kind,
        "table": table,
        "pid": pid,
        "user": s["user"] if s else "",
        "host": s["client"].rsplit(":", 1)[0] if s and s["client"] else "",
        "application": s["application"] if s else "",
        "state": s["state"] if s else "",
        "detail": detail,
        "sql": (s["query"] if s else "")[:MAX_SQL_CHARS],
    }


_PG_LOCKS = """
SELECT l.pid, n.nspname, c.relname, l.mode, l.granted
FROM pg_locks l
JOIN pg_class c ON c.oid = l.relation
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE l.locktype = 'relation' AND l.pid <> pg_backend_pid()
  AND n.nspname NOT IN ('pg_catalog', 'information_schema')
"""

# metadata locks (DDL/consultas) e locks de linha do InnoDB, já com o id da sessão (PROCESSLIST_ID)
_MY_MDL = """
SELECT t.PROCESSLIST_ID, m.OBJECT_SCHEMA, m.OBJECT_NAME, m.LOCK_TYPE, m.LOCK_STATUS
FROM performance_schema.metadata_locks m
JOIN performance_schema.threads t ON t.THREAD_ID = m.OWNER_THREAD_ID
WHERE m.OBJECT_TYPE = 'TABLE' AND t.PROCESSLIST_ID IS NOT NULL
  AND m.OBJECT_SCHEMA NOT IN ('mysql', 'performance_schema', 'information_schema', 'sys')
"""
_MY_DATA = """
SELECT t.PROCESSLIST_ID, d.OBJECT_SCHEMA, d.OBJECT_NAME, d.LOCK_MODE, d.LOCK_STATUS
FROM performance_schema.data_locks d
JOIN performance_schema.threads t ON t.THREAD_ID = d.THREAD_ID
WHERE d.LOCK_TYPE = 'TABLE' AND t.PROCESSLIST_ID IS NOT NULL
  AND d.OBJECT_SCHEMA NOT IN ('mysql', 'performance_schema', 'information_schema', 'sys')
"""


def _lock_rows(session: Session, engine: str) -> list[tuple[str, int, str, str, str]]:
    """(kind, pid, schema, tabela, modo) de locks em qualquer tabela; levanta DbAccessError."""
    rows: list[tuple[str, int, str, str, str]] = []
    if engine == "postgresql":
        for pid, schema, name, mode, granted in session.fetch_all(_PG_LOCKS):
            kind = "lock" if granted else "wait"
            rows.append((kind, int(pid), str(schema), str(name), str(mode)))
        return rows
    for pid, schema, name, mode, status in session.fetch_all(_MY_MDL):
        waiting = str(status).upper() == "PENDING"
        kind = "mdl_wait" if waiting else "mdl"
        rows.append((kind, int(pid), str(schema), str(name), str(mode)))
    for pid, schema, name, mode, status in session.fetch_all(_MY_DATA):
        waiting = str(status).upper() == "WAITING"
        kind = "wait" if waiting else "lock"
        rows.append((kind, int(pid), str(schema), str(name), str(mode)))
    return rows


def collect(session: Session, tables: list[str]) -> Collected:
    """Quem toca `tables` agora: sessões que citam a tabela no SQL, e quem segura ou espera lock.

    Cada (sessão, tabela, tipo) vira no máximo um evento por leitura.
    """
    wanted = wanted_tables(tables)
    engine = session.server_version.engine
    notes: list[str] = []
    clients = read_clients(session)
    by_pid = {s["pid"]: s for s in clients["sessions"] if not s["own"]}
    events: list[ListenEvent] = []
    seen: set[tuple[str, str, int]] = set()

    def add(kind: str, table: str, pid: int, detail: str) -> None:
        marker = (kind, table, pid)
        if marker in seen:
            return
        seen.add(marker)
        events.append(_event(kind, table, by_pid.get(pid), pid, detail))

    hidden = False
    for pid, s in by_pid.items():
        if s["query"] == HIDDEN_TEXT:
            hidden = True
            continue
        if s["state"] == "idle" or not s["query"]:
            # a última consulta de uma sessão parada já terminou: não conta como acesso agora
            continue
        for key in tables_in_sql(s["query"], wanted):
            add("access", key, pid, "")
    if hidden:
        notes.append("query_hidden")

    try:
        for kind, pid, schema, name, mode in _lock_rows(session, engine):
            found_key = match_table(wanted, schema, name)
            if found_key and pid in by_pid:
                add(kind, found_key, pid, mode)
    except DbAccessError:
        notes.append("locks_unavailable")
    return {"events": events, "notes": notes}


def probe_sources(session: Session) -> Sources:
    """O que dá para ler neste servidor; cada leitura que falha vira False, sem erro."""
    engine = session.server_version.engine

    def ok(sql: str) -> bool:
        try:
            session.fetch_all(sql)
        except DbAccessError:
            return False
        return True

    if engine == "postgresql":
        rows: list[tuple[Any, ...]] = []
        with contextlib.suppress(DbAccessError):
            rows = session.fetch_all(
                "SELECT 1 FROM pg_extension WHERE extname = 'pg_stat_statements'"
            )
        return {
            "locks": ok("SELECT 1 FROM pg_locks LIMIT 1"),
            "statements": bool(rows) and ok("SELECT 1 FROM pg_stat_statements LIMIT 1"),
            "io": ok("SELECT 1 FROM pg_stat_user_tables LIMIT 1"),
        }
    return {
        "locks": ok("SELECT 1 FROM performance_schema.data_locks LIMIT 1")
        and ok("SELECT 1 FROM performance_schema.metadata_locks LIMIT 1"),
        "statements": ok(
            "SELECT 1 FROM performance_schema.events_statements_summary_by_digest LIMIT 1"
        ),
        "io": ok("SELECT 1 FROM performance_schema.table_io_waits_summary_by_table LIMIT 1"),
    }
