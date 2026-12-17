"""Registro de erros do servidor ligado às sessões e aos usuários.

MySQL 8.0.22+: `performance_schema.error_log` guarda o log de erros em tabela. Quando o servidor
derruba uma conexão, ele grava "Aborted connection N to db: 'x' user: 'u' host: 'h' (motivo)",
com o número da conexão em `THREAD_ID`. Esse motivo é a prova do que aconteceu com uma sessão que
sumiu (queda de rede escrevendo pacotes, tempo de espera estourado...).

PostgreSQL: o equivalente são os acessos do log que o app já lê, quando ligados.

Tudo só leitura, em sessão somente leitura (ADR-008). Sem permissão ou sem a tabela, a seção
diz isso em vez de falhar.
"""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from typing import Any, Literal, TypedDict

from dbcheckup.accesslog import read_access_log
from dbcheckup.dbaccess import DbAccessError, ErrorKind, Session
from dbcheckup.server.reader import NotReadOnlyError

MAX_ENTRIES = 200

Kind = Literal["aborted_connection", "other", "connect", "disconnect", "auth_failed"]
AbortReason = Literal["net_write", "net_read", "read_timeout", "idle_timeout", "other", ""]

_ABORTED = re.compile(
    r"Aborted connection (?P<thread>\d+) to db: '(?P<db>[^']*)' user: '(?P<user>[^']*)' "
    r"host: '(?P<host>[^']*)'(?: \((?P<why>.*)\))?"
)
_LEVELS = {"System": "system", "Error": "error", "Warning": "warning", "Note": "note"}


class ErrorLogEntry(TypedDict):
    at: str
    thread_id: int | None
    level: str
    code: str
    subsystem: str
    message: str
    kind: Kind
    user: str
    host: str
    database: str
    #: "Aborted connection": por que o servidor derrubou (código estável; a tela explica)
    reason: AbortReason
    #: o motivo como o servidor escreveu, entre parênteses
    reason_text: str


class UserAborts(TypedDict):
    user: str
    aborted: int
    reasons: dict[str, int]


class ErrorLogResult(TypedDict):
    engine: str
    available: bool
    #: not_available | permission_denied | logging_off | no_log_file | ... quando não dá para ler
    reason: str | None
    source: str | None
    entries: list[ErrorLogEntry]
    aborted: int
    by_user: list[UserAborts]
    truncated: bool


def abort_reason(text: str) -> AbortReason:
    """Classifica o motivo que o MySQL escreve entre parênteses."""
    lowered = text.lower()
    if "timeout reading" in lowered:
        return "read_timeout"
    if "inactivity" in lowered or "wait_timeout" in lowered or "interactive_timeout" in lowered:
        return "idle_timeout"
    if "writing communication packets" in lowered:
        return "net_write"
    if "reading communication packets" in lowered:
        return "net_read"
    return "other" if text else ""


def parse_mysql_entry(row: tuple[Any, ...]) -> ErrorLogEntry:
    """Linha de `performance_schema.error_log`: (UNIX_TIMESTAMP(LOGGED), THREAD_ID, PRIO, ...)."""
    stamp, thread, prio, code, subsystem, data = row
    at = ""
    if isinstance(stamp, int | float | Decimal) and not isinstance(stamp, bool):
        at = dt.datetime.fromtimestamp(float(stamp), dt.UTC).isoformat(timespec="seconds")
    message = data.decode("utf-8", "replace") if isinstance(data, bytes) else str(data or "")
    entry: ErrorLogEntry = {
        "at": at,
        "thread_id": int(thread) if thread is not None else None,
        "level": _LEVELS.get(str(prio), str(prio).lower()),
        "code": str(code or ""),
        "subsystem": str(subsystem or ""),
        "message": message,
        "kind": "other",
        "user": "",
        "host": "",
        "database": "",
        "reason": "",
        "reason_text": "",
    }
    if m := _ABORTED.search(message):
        why = m["why"] or ""
        entry["kind"] = "aborted_connection"
        entry["user"] = m["user"]
        entry["host"] = m["host"]
        entry["database"] = m["db"]
        entry["reason"] = abort_reason(why)
        entry["reason_text"] = why
        if entry["thread_id"] is None:
            entry["thread_id"] = int(m["thread"])
    return entry


def _like_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _by_user(entries: list[ErrorLogEntry]) -> list[UserAborts]:
    found: dict[str, UserAborts] = {}
    for e in entries:
        if e["kind"] not in ("aborted_connection", "auth_failed") or not e["user"]:
            continue
        item = found.setdefault(e["user"], {"user": e["user"], "aborted": 0, "reasons": {}})
        item["aborted"] += 1
        key = e["reason"] or e["kind"]
        item["reasons"][key] = item["reasons"].get(key, 0) + 1
    return sorted(found.values(), key=lambda u: -u["aborted"])


def _result(
    engine: str, source: str | None, entries: list[ErrorLogEntry], *, truncated: bool
) -> ErrorLogResult:
    return {
        "engine": engine,
        "available": True,
        "reason": None,
        "source": source,
        "entries": entries,
        "aborted": sum(1 for e in entries if e["kind"] in ("aborted_connection", "auth_failed")),
        "by_user": _by_user(entries),
        "truncated": truncated,
    }


def _unavailable(engine: str, reason: str) -> ErrorLogResult:
    return {
        "engine": engine,
        "available": False,
        "reason": reason,
        "source": None,
        "entries": [],
        "aborted": 0,
        "by_user": [],
        "truncated": False,
    }


_MY_SELECT = (
    "SELECT UNIX_TIMESTAMP(LOGGED), THREAD_ID, PRIO, ERROR_CODE, SUBSYSTEM, DATA "
    "FROM performance_schema.error_log"
)


def _read_mysql(session: Session, user: str | None, thread_id: int | None) -> ErrorLogResult:
    where: list[str] = []
    params: list[Any] = []
    if thread_id is not None:
        where.append("THREAD_ID = %s")
        params.append(thread_id)
    else:
        where.append("DATA LIKE 'Aborted connection%%'")
    if user:
        where.append("DATA LIKE %s")
        params.append(f"%user: '{_like_escape(user)}' %")
    sql = f"{_MY_SELECT} WHERE {' AND '.join(where)} ORDER BY LOGGED DESC LIMIT {MAX_ENTRIES + 1}"
    try:
        rows = session.fetch_all(sql, tuple(params))
    except DbAccessError as exc:
        if exc.kind == ErrorKind.PERMISSION_DENIED:
            return _unavailable("mysql", "permission_denied")
        if exc.kind == ErrorKind.QUERY_FAILED and (
            "error_log" in exc.detail.lower() or "1146" in exc.detail
        ):
            return _unavailable("mysql", "not_available")  # antes do MySQL 8.0.22
        raise
    entries = [parse_mysql_entry(r) for r in rows[:MAX_ENTRIES]]
    return _result(
        "mysql", "performance_schema.error_log", entries, truncated=len(rows) > MAX_ENTRIES
    )


def _read_postgres(session: Session, user: str | None, thread_id: int | None) -> ErrorLogResult:
    log = read_access_log(session)
    if not log["readable"]:
        return _unavailable("postgresql", log["reason"] or "not_available")
    entries: list[ErrorLogEntry] = []
    for item in log["entries"]:
        if user and item["user"] != user:
            continue
        if thread_id is not None and item["pid"] != str(thread_id):
            continue
        if thread_id is None and item["event"] != "auth_failed":
            continue  # a lista geral destaca só os acessos recusados
        entries.append(
            {
                "at": item["at"],
                "thread_id": int(item["pid"]) if item["pid"].isdigit() else None,
                "level": "note",
                "code": "",
                "subsystem": "access_log",
                "message": item["event"],
                "kind": item["event"],  # type: ignore[typeddict-item]
                "user": item["user"],
                "host": item["client"],
                "database": item["database"],
                "reason": "",
                "reason_text": "",
            }
        )
    return _result("postgresql", log["source"], entries, truncated=log["truncated"])


def read_error_log(
    session: Session, *, user: str | None = None, thread_id: int | None = None
) -> ErrorLogResult:
    """Conexões que o servidor derrubou (MySQL) ou acessos recusados (PostgreSQL).

    `thread_id` (número da conexão) traz tudo o que o log diz daquela sessão; `user` filtra por
    conta. Sem nenhum dos dois, só as conexões derrubadas, das mais novas para as mais antigas.
    """
    if not session.read_only:
        raise NotReadOnlyError("A leitura do log de erros só roda em sessão somente leitura.")
    if session.server_version.engine == "mysql":
        return _read_mysql(session, user, thread_id)
    return _read_postgres(session, user, thread_id)
